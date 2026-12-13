import base64
import hashlib
import json
import shutil
import smtplib
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import UTC, datetime
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO, StringIO
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import ProxyHandler, Request, build_opener
from zipfile import ZIP_DEFLATED, ZipFile

import cherrypy
import yaml
from imapclient.exceptions import LoginError
from openpyxl import Workbook
from PIL import Image

from mailui.attachments import safe_filename, save_attachment
from mailui.authentication import summarize_authentication
from mailui.config import Settings
from mailui.gmail import GmailTokenError, MAIL_SCOPE, TOKEN_URL, USERINFO_URL, google_json
from mailui.message import Attachment, header_text, parse
from mailui.previews import MAX_TEXT, XLSX_MIME, PreviewError, render_preview
from mailui.server import Root, start_server
from mailui.services import Workers, compose_defaults, extract_pdf, smtp_send
from mailui.store import Store


def mail(subject, body='Test body', pdf=False):
    message = EmailMessage()
    message['Subject'] = subject
    message['From'] = 'Alice <alice@example.org>'
    message['Reply-To'] = 'reply@example.org'
    message['To'] = 'Bob <bob@example.org>, Me <me@example.org>'
    message['Message-ID'] = '<example@example.org>'
    message.set_content(body)
    if pdf:
        message.add_attachment(b'%PDF-1.7 placeholder', maintype='application', subtype='pdf', filename='Document.pdf')
    return message.as_bytes()


class Fixture(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.config = self.path / 'config.yaml'
        self.config.write_text('''
unknown_option: preserved
imap: {host: imap.example.org, username: imap-user, password: imap-secret, folders: [INBOX, Archive]}
smtp: {host: smtp.example.org, username: me@example.org, password: smtp-secret}
labels: [Work, Finance]
retention: {per_folder: 2, received_total: 3, sent: 2}
''')
        self.settings = Settings(self.config)
        self.store = Store(self.settings)

    def ingest(self, folder, uid, subject, arrival, **kw):
        self.store.ingest(folder, 1, [(uid, mail(subject, **kw), arrival)])

    def subjects(self, view='all', name='', query=''):
        return [record['subject'] for record in self.store.list(view, name, query)]

    def id(self, subject):
        return next(row['id'] for row in self.store.list() if row['subject'] == subject)


class ModeTests(unittest.TestCase):
    def test_desktop_mode_explains_missing_pywebview_before_startup(self):
        import main

        with (
            patch.object(sys, 'argv', ['main.py']),
            patch.dict(sys.modules, {'webview': None}),
            patch.dict(main.os.environ),
            patch.object(main.os, 'umask'),
            patch.object(main, 'Settings') as settings,
            patch('sys.stderr', new_callable=StringIO) as stderr,
        ):
            with self.assertRaises(SystemExit) as exc:
                main.main()
        self.assertEqual(exc.exception.code, 2)
        self.assertIn('uv sync --locked --extra desktop', stderr.getvalue())
        self.assertIn('--browser', stderr.getvalue())
        settings.assert_not_called()

    def test_desktop_mode_explains_gtk_backend_import_failure(self):
        import main

        for error in (ModuleNotFoundError("No module named 'gi'"), ValueError('Namespace WebKit2 not available')):
            with (
                self.subTest(error=error),
                patch.object(sys, 'argv', ['main.py']),
                patch.dict(sys.modules, {'webview': Mock()}),
                patch.dict(main.os.environ),
                patch.object(main.os, 'umask'),
                patch.object(main, 'Settings') as settings,
                patch.object(main, 'import_module', side_effect=error) as load_backend,
                patch('sys.stderr', new_callable=StringIO) as stderr,
            ):
                with self.assertRaises(SystemExit) as exc:
                    main.main()
                self.assertEqual(exc.exception.code, 2)
                self.assertIn(str(error), stderr.getvalue())
                self.assertIn('--system-site-packages', stderr.getvalue())
                self.assertIn('--browser', stderr.getvalue())
                load_backend.assert_called_once_with('webview.platforms.gtk')
                settings.assert_not_called()

    def test_service_modes_do_not_import_gui_modules(self):
        # A fresh interpreter catches even attempted (and caught) optional imports.
        script = '''
import sys
from unittest.mock import DEFAULT, patch

class RejectGUI:
    def find_spec(self, name, *args):
        if name.split('.')[0] in {
            'webview', 'webbrowser', 'gi', 'gtk', 'tkinter', '_tkinter',
            'qtpy', 'PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'wx',
        }:
            raise AssertionError(f'Unexpected GUI import: {name}')

sys.meta_path.insert(0, RejectGUI())
import main

for mode in ('--headless', '--serve', '--sync-once'):
    sys.argv = ['main.py', mode]
    with patch.multiple(main, Settings=DEFAULT, Store=DEFAULT, Workers=DEFAULT,
                        Root=DEFAULT, start_server=DEFAULT) as stubs, patch('cherrypy.engine') as engine:
        stubs['Settings'].return_value.configure_mock(imap_log_level='WARNING', log_level='WARNING')
        result = main.main()
        if mode == '--sync-once':
            assert result == 0
            stubs['Workers'].return_value.run_sync.assert_called_once()
            stubs['start_server'].assert_not_called()
        else:
            assert stubs['Root'].call_args.kwargs['desktop'] is False
            stubs['start_server'].assert_called_once()
            engine.block.assert_called_once()
'''
        result = subprocess.run([sys.executable, '-c', script], cwd=Path(__file__).resolve().parents[1],
                                check=False, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)


class ConfigTests(Fixture):
    def test_google_proxy_url_validation(self):
        config = yaml.safe_load(self.config.read_text())
        oauth = {'client_id': 'id', 'client_secret': 'secret'}
        config['imap'] = {'host': 'imap.gmail.com', 'username': 'me@gmail.com', 'auth': 'gmail_oauth2', 'oauth': oauth}
        for value in ('socks5://host:1080', 'http://host:99999', 'http://user:private@host/path', True):
            oauth['proxy'] = value
            self.config.write_text(yaml.safe_dump(config))
            with self.assertRaisesRegex(ValueError, 'imap.oauth.proxy must be an HTTP proxy URL') as exc:
                Settings(self.config)
            self.assertNotIn('private', str(exc.exception))
        oauth['proxy'] = 'http://[::1]:8080'
        self.config.write_text(yaml.safe_dump(config))
        self.assertEqual(Settings(self.config).imap['oauth']['proxy'], oauth['proxy'])

    def test_headless_listener_settings_require_loopback_and_fixed_port(self):
        self.assertEqual((self.settings.server_host, self.settings.server_port), ('127.0.0.1', 8765))
        config = yaml.safe_load(self.config.read_text())
        for host, expected in [('localhost', '127.0.0.1'), ('127.0.0.2', '127.0.0.2'), ('::1', '::1')]:
            config['server'] = {'host': host, 'port': 18765}
            self.config.write_text(yaml.safe_dump(config))
            result = Settings(self.config)
            self.assertEqual((result.server_host, result.server_port), (expected, 18765))
        for host in ('0.0.0.0', '::', '192.168.1.10', 'example.org'):
            config['server']['host'] = host
            self.config.write_text(yaml.safe_dump(config))
            with self.assertRaisesRegex(ValueError, 'server.host'):
                Settings(self.config)
        for port in (0, 65536, '8765', True):
            config['server'] = {'host': '127.0.0.1', 'port': port}
            self.config.write_text(yaml.safe_dump(config))
            with self.assertRaisesRegex(ValueError, 'port'):
                Settings(self.config)


class AuthenticationTests(Fixture):
    def test_results_use_one_trusted_receiving_header(self):
        raw = (b'Authentication-Results: mx.example.org.fake; dmarc=pass\r\n'
               b'Authentication-Results: =?UTF-8?Q?mx.example.org?=; dmarc=pass\r\n'
               b'Authentication-Results: MX.EXAMPLE.ORG 1; (ignore; dmarc=pass) spf=pass;\r\n'
               b' dkim=fail reason="bad; dmarc=pass"; dkim=pass; dmarc=fail; arc=pass\r\n'
               b'Authentication-Results: mx.example.org; dmarc=pass\r\n'
               b'Received-SPF: pass (sender assertion)\r\nDKIM-Signature: v=1; b=signature\r\n'
               b'From: Alice <alice@example.com>\r\nReply-To: replies@different.example.org\r\n\r\nText')
        result = summarize_authentication(raw, {'mx.example.org'})
        self.assertTrue(result['trusted'])
        self.assertEqual(result['authserv_id'], 'mx.example.org')
        self.assertEqual(result['results'], {'spf': ['pass'], 'dkim': ['fail', 'pass'], 'dmarc': ['fail'], 'arc': ['pass']})
        self.assertEqual(result['received_spf'], 'pass')
        self.assertTrue(result['dkim_signature_present'])
        self.assertTrue(result['reply_to_mismatch'])
        report = summarize_authentication(raw, set())
        self.assertFalse(report['trusted'])
        self.assertEqual(report['authserv_id'], 'mx.example.org.fake')
        self.assertEqual(report['results'], {'dmarc': ['pass']})

    def test_dkim_signature_and_spf_claim_are_not_confirmed_results(self):
        raw = b'DKIM-Signature: v=1; b=fake\nReceived-SPF: pass\n\nBody'
        report = summarize_authentication(raw, {'mx.example.org'})
        self.assertFalse(report['trusted'])
        self.assertEqual(report['results'], {})
        self.assertEqual(report['received_spf'], 'pass')
        self.assertTrue(report['dkim_signature_present'])
        self.assertFalse(report['reply_to_mismatch'])

    def test_authserv_config_requires_exact_service_ids(self):
        config = yaml.safe_load(self.config.read_text())
        config['imap']['trusted_authserv_ids'] = ['MX.Example.org.']
        self.config.write_text(yaml.safe_dump(config))
        self.assertEqual(Settings(self.config).trusted_authserv_ids, {'mx.example.org'})
        config['imap']['trusted_authserv_ids'] = ['*.example.org']
        self.config.write_text(yaml.safe_dump(config))
        with self.assertRaisesRegex(ValueError, 'trusted_authserv_ids'):
            Settings(self.config)


class StorageTests(Fixture):
    def test_threaded_pages_use_first_matching_message_and_preserve_message_filters(self):
        self.settings.global_limit = 10
        def thread_mail(subject, headers):
            return f'Subject: {subject}\n{headers}\n\nBody'.encode()

        self.store.ingest('Archive', 1, [
            (1, thread_mail('Re: Project', 'Message-ID: <child@example.org>\nIn-Reply-To: <parent@example.org>'), 20),
            (2, thread_mail('Re: Project update', 'Message-ID: <leaf@example.org>\nReferences:\n <child@example.org>'), 30),
        ])
        self.store.ingest('INBOX', 1, [
            (1, thread_mail('Project', 'Message-ID: <parent@example.org>'), 10),
            (2, thread_mail('Project', 'Message-ID: <unrelated@example.org>'), 25),
        ])
        # A mailbox created before threading must produce the same result after local backfill.
        with self.store.transaction(write=True) as db:
            db.execute('ALTER TABLE messages DROP COLUMN thread_ids')
        self.store = Store(Settings(self.config))
        inbox = self.store.list(view='folder', name='INBOX', order='asc')
        parent, unrelated = (row['id'] for row in inbox)
        child = self.id('Re: Project')
        leaf = self.id('Re: Project update')
        self.store.change(parent, {'action': 'read', 'value': True})

        rows, total = self.store.page(threaded=True, order='desc', limit=1)
        self.assertEqual((total, rows[0]['id'], rows[0]['thread_count'], rows[0]['date']), (2, parent, 3, 30))
        self.assertTrue(rows[0]['is_read'])
        self.assertFalse(rows[0]['thread_is_read'])
        self.assertEqual(self.store.page(threaded=True, offset=3), ([], 2))
        self.assertEqual(self.store.page(threaded=True, order='asc', limit=1, offset=1)[0][0]['id'], parent)
        inbox_rows, _ = self.store.page(threaded=True, view='folder', name='INBOX')
        self.assertEqual([(row['id'], row['date']) for row in inbox_rows], [(parent, 30), (unrelated, 25)])
        self.assertEqual(self.store.page(threaded=True, query='subject:update')[0][0]['id'], leaf)
        archive, _ = self.store.page(threaded=True, view='folder', name='Archive')
        self.assertEqual((archive[0]['id'], archive[0]['thread_count']), (child, 2))
        self.assertEqual([msg['id'] for msg in self.store.thread_members(leaf)], [parent, child, leaf])
        self.store.change(child, {'action': 'delete'})
        self.assertEqual([msg['id'] for msg in self.store.thread_members(parent)], [parent, leaf])
        self.assertEqual([msg['id'] for msg in self.store.thread_members(child)], [child])
        self.store.change(leaf, {'action': 'delete'})
        self.assertEqual([(row['id'], row['date']) for row in self.store.page(threaded=True)[0]],
                         [(unrelated, 25), (parent, 10)])

    def test_storage_stats_deduplicate_memberships_and_match_saved_searches(self):
        self.settings.save_search('Trips', 'subject:vac')
        self.settings.save_search('Empty', 'subject:missing')
        vacation = mail('Vacation', pdf=True)
        self.store.ingest('INBOX', 1, [(1, vacation, 10)])
        self.store.ingest('Archive', 1, [(1, vacation, 10)])
        self.store.change(self.id('Vacation'), {'action': 'labels', 'value': ['Work', 'Finance']})
        normal = mail('Other')
        self.store.add_sent(normal)
        self.ingest('INBOX', 2, 'Vacation trash', 20)
        self.store.change(self.id('Vacation trash'), {'action': 'delete'})
        # Simulate attachment rows from a pre-Statistics database.
        with self.store.transaction(write=True) as db:
            db.execute('ALTER TABLE attachments DROP COLUMN size_bytes')
        self.store = Store(self.settings)
        report = self.store.storage_stats()
        starred = {'message_count': 1, 'message_bytes': len(vacation),
                   'attachment_count': 1, 'attachment_bytes': len(b'%PDF-1.7 placeholder')}
        self.assertEqual(report['starred'], starred)
        self.assertEqual(report['labels'], {'Work': starred, 'Finance': starred})
        self.assertEqual(report['search_folders']['Trips'], starred)
        self.assertEqual(report['search_folders']['Empty']['message_count'], 0)
        self.assertEqual(report['unstarred'], {'message_count': 1, 'message_bytes': len(normal),
                                             'attachment_count': 0, 'attachment_bytes': 0})
        self.assertEqual(report['trash']['message_count'], 1)
        self.assertEqual(report['all']['message_count'], 3)
        with self.store.transaction() as db:
            self.assertEqual(db.execute('SELECT size_bytes FROM attachments').fetchone()[0], starred['attachment_bytes'])
        self.assertEqual(self.store.storage_stats(), report)

    def test_sidebar_unread_counts_follow_local_message_state(self):
        self.ingest('INBOX', 1, 'Shared', 10)
        self.ingest('Archive', 1, 'Shared', 10)
        self.ingest('INBOX', 2, 'Inbox only', 20)
        shared = self.id('Shared')
        counts = self.store.sidebar_counts
        self.assertEqual(counts()['all'], 2)
        self.assertEqual(counts()['folders']['INBOX'], 2)
        self.assertEqual(counts()['folders']['Archive'], 1)
        self.store.change(shared, {'action': 'read', 'value': True})
        self.assertEqual(counts()['all'], 1)
        self.assertEqual(counts()['folders']['Archive'], 0)
        self.store.change(shared, {'action': 'read', 'value': False})
        self.store.change(shared, {'action': 'delete'})
        self.assertEqual(counts()['all'], 1)
        self.assertEqual(counts()['folders']['Archive'], 0)
        self.store.change(shared, {'action': 'restore'})
        self.assertEqual(counts()['all'], 2)
        self.assertEqual(counts()['folders']['Archive'], 1)

    def test_page_counts_distinct_messages_in_the_active_view(self):
        self.ingest('INBOX', 1, 'Vacation plan', 10)
        self.ingest('Archive', 1, 'Vacation plan', 10)
        self.ingest('Archive', 2, 'Vacation photos', 20)
        self.ingest('INBOX', 2, 'Unrelated', 30)
        records, total = self.store.page(query='vac', limit=1, offset=1)
        self.assertEqual(total, 2)
        self.assertEqual([record['subject'] for record in records], ['Vacation plan'])
        self.assertNotIn('page_total', records[0])
        self.assertEqual(self.store.page(view='folder', name='INBOX', query='vac', offset=10), ([], 1))
        self.store.change(self.id('Vacation photos'), {'action': 'delete'})
        self.assertEqual(self.store.page(query='vac', limit=1, offset=1), ([], 1))
        self.assertEqual(self.store.page(view='trash', query='vac')[1], 1)
        self.assertEqual(self.store.page(query='nomatch'), ([], 0))

    def test_new_label_stars_and_protects_message(self):
        self.ingest('INBOX', 1, 'labelled', 1)
        self.ingest('Archive', 1, 'labelled', 1)
        mid = self.id('labelled')
        self.store.change(mid, {'action': 'labels', 'value': ['Work']})
        self.assertTrue(self.store.list('folder', 'Archive')[0]['starred'])
        for uid in (2, 3):
            self.ingest('INBOX', uid, f'new {uid}', uid)
        self.assertEqual(self.subjects('folder', 'INBOX'), ['new 3', 'new 2', 'labelled'])
        self.store.change(mid, {'action': 'labels', 'value': []})
        self.assertTrue(self.store.detail(mid)['starred'])
        self.store.change(mid, {'action': 'star', 'value': False})
        self.assertFalse(self.store.detail(mid)['starred'])
        self.store.change(mid, {'action': 'labels', 'value': []})
        self.assertFalse(self.store.detail(mid)['starred'])
        self.store.change(mid, {'action': 'labels', 'value': ['Finance']})
        self.assertTrue(self.store.detail(mid)['starred'])

    def test_sort_columns_support_unicode_and_stable_ties(self):
        for uid, title, sender in [(1, 'Бета', 'alice@example.org'), (2, 'альфа', 'zoe@example.org')]:
            value = EmailMessage()
            value['Subject'] = title
            value['From'] = sender
            value.set_content('Test')
            self.store.ingest('INBOX', 1, [(uid, value.as_bytes(), uid)])
        values = lambda key, order: [row['subject'] for row in self.store.list(sort_by=key, order=order)]
        self.assertEqual(values('subject', 'asc'), ['альфа', 'Бета'])
        self.assertEqual(values('subject', 'desc'), ['Бета', 'альфа'])
        self.assertEqual(values('from', 'asc'), ['Бета', 'альфа'])
        self.assertEqual(values('date', 'desc'), ['альфа', 'Бета'])
        self.assertEqual(values('star', 'desc'), ['альфа', 'Бета'])
        self.store.change(self.id('Бета'), {'action': 'star', 'value': True})
        self.assertEqual(values('star', 'desc'), ['Бета', 'альфа'])
        self.assertEqual(values('star', 'asc'), ['альфа', 'Бета'])
        with self.assertRaises(ValueError):
            self.store.list(sort_by='invalid')

    def test_dedup_folder_retention_and_global_limit(self):
        self.ingest('INBOX', 1, 'shared', 1)
        self.ingest('Archive', 1, 'shared', 1)
        mid = self.id('shared')
        self.store.change(mid, {'action': 'labels', 'value': ['Work']})
        self.store.change(mid, {'action': 'star', 'value': False})
        self.assertEqual(self.subjects(), ['shared'])
        self.ingest('INBOX', 2, 'middle', 2)
        self.ingest('INBOX', 3, 'new', 3)
        self.assertEqual(self.subjects('folder', 'INBOX'), ['new', 'middle'])
        self.assertEqual(self.subjects('folder', 'Archive'), ['shared'])
        self.assertEqual(self.subjects('label', 'Work'), ['shared'])
        self.ingest('INBOX', 7, 'shared', 1)
        self.assertEqual(self.subjects('folder', 'INBOX'), ['new', 'middle'])
        self.ingest('INBOX', 8, 'middle', 2)
        self.ingest('Other', 1, 'latest', 4)
        self.assertEqual(self.subjects(), ['latest', 'new', 'middle'])
        self.assertEqual(self.subjects('folder', 'Archive'), [])
        self.store = Store(Settings(self.config))
        self.assertEqual(self.store.missing('INBOX', 1, [1, 8, 12]), [12])
        self.assertEqual(self.subjects(), ['latest', 'new', 'middle'])

    def test_restore_preserves_state_and_protects_every_folder(self):
        self.ingest('INBOX', 1, 'shared', 1)
        self.ingest('Removed', 1, 'shared', 1)
        mid = self.id('shared')
        self.store.change(mid, {'action': 'read', 'value': True})
        self.store.change(mid, {'action': 'labels', 'value': ['Work']})
        self.store.change(mid, {'action': 'star', 'value': False})
        self.store.change(mid, {'action': 'delete'})
        self.assertEqual(self.subjects('trash'), ['shared'])
        self.assertEqual(self.subjects(), [])
        self.assertNotIn('Removed', self.store.folders())
        for uid in (2, 3):
            self.ingest('INBOX', uid, f'message {uid}', uid)
        self.assertEqual(self.store.change(mid, {'action': 'restore'}), {'auto_starred': True})
        self.assertEqual(self.subjects('folder', 'INBOX'), ['message 3', 'message 2', 'shared'])
        self.assertEqual(self.subjects('folder', 'Removed'), ['shared'])
        self.assertIn('Removed', self.store.folders())
        record = self.store.detail(mid)
        self.assertEqual(record['labels'], ['Work'])
        self.assertTrue(record['is_read'])
        self.assertTrue(record['starred'])
        self.assertIsNone(record['trashed_at'])

    def test_expiry_and_suppression_across_uidvalidity(self):
        self.ingest('INBOX', 1, 'trashed', 100)
        mid = self.id('trashed')
        self.store.change(mid, {'action': 'star', 'value': True})
        self.store.change(mid, {'action': 'delete'})
        trashed_at = self.store.detail(mid)['trashed_at']
        self.store.maintain(now=trashed_at + 6 * 86400)
        self.assertEqual(self.subjects('trash'), ['trashed'])
        with self.assertLogs('mailui.retention', level='INFO') as captured:
            self.store.maintain(now=trashed_at + 7 * 86400)
        self.assertIn('Trash expiry purged 1 messages', captured.output[0])
        fresh = Store(Settings(self.config))
        fresh.ingest('INBOX', 2, [(1, mail('trashed'), 101)])
        fresh.ingest('Archive', 1, [(10, mail('trashed'), 102)])
        self.assertEqual(fresh.list(), [])
        self.assertEqual(fresh.list('trash'), [])
        self.assertEqual(fresh.list(query='trashed'), [])

    def test_sent_uses_separate_star_exempt_retention(self):
        mid = self.store.add_sent(mail('important'), 1)
        self.store.change(mid, {'action': 'star', 'value': True})
        self.store.add_sent(mail('also received'), 2)
        self.ingest('INBOX', 1, 'also received', 2)
        self.store.add_sent(mail('third'), 3)
        self.store.add_sent(mail('fourth'), 4)
        self.assertEqual(self.subjects('sent'), ['fourth', 'third', 'important'])
        self.assertEqual(self.subjects('folder', 'INBOX'), ['also received'])
        self.store.change(mid, {'action': 'delete'})
        self.assertEqual(self.subjects('trash'), ['important'])
        self.assertEqual(self.store.change(mid, {'action': 'restore'}), {'auto_starred': False})
        self.assertEqual(self.subjects('sent'), ['fourth', 'third', 'important'])

    def test_boolean_search_precedence_groups_and_saved_search_totals(self):
        self.settings.global_limit = 10
        for uid, subject in enumerate(('Vacation plan', 'Vacation hotel', 'Trip plan', 'Rock and roll'), 1):
            folder = 'INBOX' if uid < 3 else 'Archive'
            self.ingest(folder, uid, subject, uid)
        self.assertEqual(self.subjects(query='subject:vac OR subject:trip AND subject:hotel'),
                         ['Vacation hotel', 'Vacation plan'])
        self.assertEqual(self.subjects(query='(subject:vac or subject:trip) aNd NoT subject:hotel'),
                         ['Trip plan', 'Vacation plan'])
        self.assertEqual(self.subjects(query='vacation NOT hotel'), ['Vacation plan'])
        self.assertEqual(self.subjects(query='NOT (vacation OR trip)'), ['Rock and roll'])
        self.assertEqual(self.subjects(query='NOT NOT trip'), ['Trip plan'])
        self.assertEqual(self.subjects(query='"and"'), ['Rock and roll'])
        self.assertEqual(self.subjects(query='subject:and'), ['Rock and roll'])
        self.assertEqual(self.subjects(query='"rock and roll"'), ['Rock and roll'])
        for malformed in ('OR trip', 'trip AND', '(trip OR vacation', 'trip)', 'trip OR OR vacation',
                          'NOT ' * 25 + 'trip', ' OR '.join(['trip'] * 130)):
            self.assertEqual(self.subjects(query=malformed), [], malformed)
        # Deepest allowed grouped mixed expression must still be valid SQLite.
        nested = 'NOT (vacation OR ' * 11 + 'trip' + ')' * 11
        self.subjects(query=nested)
        self.settings.save_search('Plans', '(vacation OR trip) NOT hotel')
        self.store.change(self.id('Trip plan'), {'action': 'delete'})
        visible = self.subjects('search', 'Plans', self.settings.searches()['Plans'])
        self.assertEqual(visible, ['Vacation plan'])
        self.assertEqual(self.store.storage_stats()['search_folders']['Plans']['message_count'], len(visible))
        self.assertEqual(self.subjects('trash', query='NOT hotel'), ['Trip plan'])

    def test_field_queries_and_pdf_index_update(self):
        self.ingest('Archive', 1, 'Vacation plan', 10, pdf=True)
        mid = self.id('Vacation plan')
        self.assertEqual(self.subjects(query='from:Alice to:bob subject:"vacation plan"'), ['Vacation plan'])
        self.assertEqual(self.subjects(query='from:bob'), [])
        self.assertEqual(self.subjects(query='from:ali to:bo subject:vac pl'), ['Vacation plan'])
        self.assertEqual(self.subjects(query='subject:"vacation pl'), ['Vacation plan'])
        self.assertEqual(self.subjects(query='subject:"vacation pl"'), [])
        self.assertEqual(self.subjects(query='cation'), [])
        self.assertEqual(self.subjects(query='from:'), [])
        self.assertEqual(self.subjects(query='отп'), [])
        self.settings.save_search('Russian PDFs', 'отп from:ali')
        self.assertEqual(tuple(self.store.next_ocr()), (mid, 0))
        self.store.finish_ocr(mid, 0, 'ОТПУСК <2026>')
        self.assertEqual(self.subjects(query=self.settings.searches()['Russian PDFs']), ['Vacation plan'])
        self.assertEqual(self.subjects(query='" OR 1=1; --'), [])
        self.store.change(mid, {'action': 'delete'})
        self.assertEqual(self.subjects(query='отпуск'), [])
        self.assertEqual(self.subjects('trash', query='отпуск'), ['Vacation plan'])
        self.assertEqual(yaml.safe_load(self.config.read_text())['unknown_option'], 'preserved')
        self.assertEqual(Settings(self.config).searches(), {'Russian PDFs': 'отп from:ali'})
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)

    def test_existing_fts_index_is_upgraded_using_local_mail_and_saved_ocr(self):
        message = EmailMessage()
        message['Subject'] = 'Vacation plan'
        message.set_content('Test body')
        message.add_attachment(b'%PDF-1.6', maintype='application', subtype='pdf', filename='scan.pdf')
        message.add_attachment('<p>Backfill attachment</p>', subtype='html', filename='report.html')
        self.store.ingest('Archive', 1, [(1, message.as_bytes(), 10)])
        mid = self.id('Vacation plan')
        # Use the previous FTS5 schema and put a term only in the index to verify
        # that migration copies existing PDF text instead of extracting it again.
        with closing(sqlite3.connect(self.settings.database)) as db, db:
            db.execute('DROP TABLE mail_index_ru')
            db.execute('DROP TABLE mail_index')
            db.execute('CREATE VIRTUAL TABLE "mail_index" USING fts5(subject, sender, recipients, body, pdf_text)')
            db.execute('CREATE VIRTUAL TABLE mail_index_ru USING fts5(subject, sender, recipients, body, pdf_text, detail=column)')
            db.execute('INSERT INTO mail_index(rowid, subject, sender, recipients, body, pdf_text) VALUES (?, ?, ?, ?, ?, ?)',
                       (mid, 'Vacation plan', 'Alice', 'Bob', 'Test body', 'письмами'))

        self.store = Store(Settings(self.config))
        self.assertEqual(self.subjects(query='from:ali subject:"vacation plan" письм'), ['Vacation plan'])
        self.assertEqual(self.subjects(query='письмо'), ['Vacation plan'])
        self.assertEqual(self.subjects(query='"backfill attachment"'), ['Vacation plan'])
        self.store.finish_ocr(mid, 0, 'replacement text')
        self.assertEqual(self.subjects(query='письмо'), [])
        self.assertEqual(self.subjects(query='replacement'), ['Vacation plan'])
        self.store = Store(Settings(self.config))
        self.assertEqual(self.subjects(query='backfill replacement'), ['Vacation plan'])

    def test_text_and_html_attachment_contents_are_searchable(self):
        message = EmailMessage()
        message['Subject'] = 'Project files'
        message.set_content('Checklist')
        message.add_attachment('Письмами & plain report', charset='windows-1251', filename='notes.txt')
        message.add_attachment('<head><title>unsearchabletitle</title></head><h2>Formatted &amp; visible notes</h2>'
                               '<strong id="unsearchableattribute">status</strong>'
                               '<script>unsearchablescript</script><style>unsearchablestyle</style>',
                               subtype='html', filename='report.html')
        message.add_attachment(b'oversizedsecret ' + b'x' * MAX_TEXT,
                               maintype='application', subtype='octet-stream', filename='big.txt')
        message.add_attachment(b'binarysecret', maintype='application', subtype='octet-stream', filename='other.bin')
        message.add_attachment(b'octetnote', maintype='application', subtype='octet-stream', filename='octet.txt')
        self.store.ingest('Archive', 1, [(1, message.as_bytes(), 10)])

        for query in ('subject:project checklist "visible notes" "plain report"', 'письмо visible', 'octetnote'):
            self.assertEqual(self.subjects(query=query), ['Project files'], query)
        for query in ('"письмо"', 'subject:formatted', 'unsearchabletitle OR unsearchableattribute OR unsearchablescript OR unsearchablestyle',
                      'oversizedsecret OR binarysecret'):
            self.assertEqual(self.subjects(query=query), [], query)

    def test_russian_inflections_respect_fields_quotes_and_boolean_search(self):
        self.ingest('Archive', 1, 'Работа с договорами', 10, body='Письмами с отчётом.', pdf=True)
        self.ingest('INBOX', 1, 'Other mail', 20, body='Читаю договоры.')
        self.assertEqual(self.subjects(query='subject:договор'), ['Работа с договорами'])
        self.assertEqual(self.subjects(query='subject:догов'), ['Работа с договорами'])
        self.assertEqual(self.subjects(query='subject:"договор"'), [])
        self.assertEqual(self.subjects(query='subject:"с договорами"'), ['Работа с договорами'])
        self.assertEqual(self.subjects(query='subject:письмо'), [])
        self.assertEqual(self.subjects(query='from:ali (письмо OR vacation) отчет'), ['Работа с договорами'])
        self.assertEqual(self.subjects(query='договор NOT письмо'), ['Other mail'])
        self.assertEqual(self.subjects(query='переезд'), [])

        mid = self.id('Работа с договорами')
        self.store.finish_ocr(mid, 0, 'Подготовка к переезду')
        self.settings.save_search('Relocation', 'переезд')
        self.assertEqual(self.subjects('search', 'Relocation', self.settings.searches()['Relocation']), ['Работа с договорами'])
        self.assertEqual(self.store.storage_stats()['search_folders']['Relocation']['message_count'], 1)

        self.store.change(mid, {'action': 'delete'})
        self.assertEqual(self.subjects('trash', query='переезд'), ['Работа с договорами'])
        self.store.maintain(now=datetime.now(UTC).timestamp() + (self.settings.trash_days + 1) * 86400)
        with self.store.transaction() as db:
            self.assertIsNone(db.execute('SELECT rowid FROM mail_index_ru WHERE rowid=?', (mid,)).fetchone())

    def test_original_headers_keep_order_repeats_and_folding(self):
        raw = (b'Received: first\r\nReceived: second\r\n\tcontinuation\r\n'
               b'Subject: =?UTF-8?Q?encoded?=\r\n\r\nBody text')
        headers = header_text(raw)
        self.assertEqual(headers, 'Received: first\nReceived: second\r\n\tcontinuation\nSubject: =?UTF-8?Q?encoded?=')
        self.assertEqual(header_text(b'\r\nBody text\n\nMore'), '')
        self.assertEqual(header_text(b'Subject: heading\nMalformatted body paragraph'), 'Subject: heading')

    def test_html_rendering_removes_active_content(self):
        message = EmailMessage()
        message.set_content('<p onclick="alert(1)">Привет &amp; hi</p><script>alert(1)</script>'
                            '<img src="https://example.org/a"><a href="javascript:alert(1)">click</a>'
                            '<svg><script>alert(1)</script></svg>', subtype='html')
        fields, _ = parse(message.as_bytes())
        self.assertEqual(fields['html'].strip(), '<p>Привет &amp; hi</p>click')
        self.assertIn('Привет & hi', fields['body'])


class AttachmentTests(Fixture):
    def test_xlsx_preview_values_tabs_and_limits(self):
        book = Workbook()
        sheet = book.active
        sheet.title = 'Summary'
        sheet.append(['PrivateSheetHeader', '<img src=x>', '=2+2', 17])
        sheet['U2'] = 'Out of bounds'
        sheet['A101'] = 'Out of bounds'
        book.create_sheet('Other')['B2'] = 'x' * 513
        data = BytesIO()
        book.save(data)
        book.close()
        raw = data.getvalue()
        attachment = Attachment('report.XLSX', 'application/octet-stream', raw)

        payload, mime, pages = render_preview(attachment, self.settings, 1)
        self.assertEqual((mime, pages), ('application/json', None))
        self.assertEqual(json.loads(payload), {'sheets': ['Summary', 'Other'],
                                              'rows': [['PrivateSheetHeader', '<img src=x>', '', '17']], 'limited': True})
        other = json.loads(render_preview(attachment, self.settings, 2)[0])
        self.assertEqual(other['rows'], [[], ['', 'x' * 512 + '…']])
        self.assertTrue(other['limited'])
        with self.assertRaisesRegex(PreviewError, 'worksheet is not available'):
            render_preview(attachment, self.settings, 3)

        message = EmailMessage()
        message['Subject'] = 'Workbook attached'
        message.set_content('Body')
        message.add_attachment(raw, maintype='application', subtype=XLSX_MIME.split('/')[1], filename='report.xlsx')
        self.store.ingest('Archive', 1, [(1, message.as_bytes(), 10)])
        self.assertEqual(self.subjects(query='PrivateSheetHeader'), [])

    def test_xlsx_preview_rejects_bad_zip_and_oversized_unpacked_data(self):
        with self.assertLogs('mailui.actions', 'DEBUG') as captured:
            with self.assertRaisesRegex(PreviewError, 'not a readable .xlsx archive'):
                render_preview(Attachment('broken.xlsx', XLSX_MIME, b'not a zip'), self.settings, 1)
        self.assertIn('XLSX preview failed at ZIP archive (BadZipFile)', captured.output[0])
        with self.assertRaisesRegex(PreviewError, 'older Excel workbook or an encrypted workbook'):
            render_preview(Attachment('legacy.xlsx', XLSX_MIME, bytes.fromhex('d0cf11e0a1b11ae1')), self.settings, 1)
        data = BytesIO()
        with ZipFile(data, 'w', compression=ZIP_DEFLATED) as archive:
            archive.writestr('compressed.xml', b'x' * 4096)
        with patch('mailui.previews.MAX_XLSX_UNPACKED', 2048), self.assertRaisesRegex(PreviewError, 'too large'):
            render_preview(Attachment('large.xlsx', XLSX_MIME, data.getvalue()), self.settings, 1)
        with self.assertRaisesRegex(PreviewError, 'does not contain an Excel .xlsx workbook'):
            render_preview(Attachment('not-excel.xlsx', XLSX_MIME, data.getvalue()), self.settings, 1)

    def test_xlsx_preview_accepts_empty_fill_without_losing_date_styles(self):
        book = Workbook()
        book.active.append(['Example', datetime(2026, 12, 8, 15, 30)])
        data = BytesIO()
        book.save(data)
        book.close()
        modified = BytesIO()
        with ZipFile(data) as original, ZipFile(modified, 'w', compression=ZIP_DEFLATED) as archive:
            for name in original.namelist():
                content = original.read(name)
                if name == 'xl/styles.xml':
                    self.assertIn(b'<fill><patternFill/></fill>', content)
                    content = content.replace(b'<fill><patternFill/></fill>', b'<fill/>', 1)
                archive.writestr(name, content)
        payload, _, _ = render_preview(Attachment('empty-fill.xlsx', XLSX_MIME, modified.getvalue()), self.settings, 1)
        self.assertEqual(json.loads(payload)['rows'], [['Example', '2026-12-08 15:30:00']])

    def test_xlsx_preview_rejects_xml_entities(self):
        book = Workbook()
        book.active['A1'] = 'Value'
        data = BytesIO()
        book.save(data)
        book.close()
        modified = BytesIO()
        with ZipFile(data) as original, ZipFile(modified, 'w', compression=ZIP_DEFLATED) as archive:
            for name in original.namelist():
                content = original.read(name)
                if name == 'xl/worksheets/sheet1.xml':
                    content = b'<!DOCTYPE worksheet [<!ENTITY x "unexpected">]>' + content.replace(b'>Value<', b'>&x;<')
                archive.writestr(name, content)
        with self.assertLogs('mailui.actions', 'DEBUG') as captured:
            with self.assertRaisesRegex(PreviewError, 'Could not read this spreadsheet'):
                render_preview(Attachment('entity.xlsx', XLSX_MIME, modified.getvalue()), self.settings, 1)
        self.assertIn('XLSX preview failed at workbook metadata (ValueError)', captured.output[0])
        self.assertNotIn('unexpected', captured.output[0])

    def test_text_and_image_previews_do_not_render_active_markup(self):
        content = b'<svg><script>alert(1)</script></svg>'
        self.assertEqual(render_preview(Attachment('source.svg', 'image/svg+xml', content), self.settings, 1),
                         (content, 'text/plain; charset=utf-8', None))
        with self.assertRaises(PreviewError):
            render_preview(Attachment('fake.png', 'image/png', content), self.settings, 1)
        image_file = BytesIO()
        with Image.new('RGB', (10, 10)) as image:
            image.save(image_file, 'PNG')
        png = image_file.getvalue()
        self.assertEqual(render_preview(Attachment('image.png', 'application/octet-stream', png), self.settings, 1),
                         (png, 'image/png', None))

    def test_label_colors_and_plain_labels(self):
        self.assertEqual(self.settings.label_colors, {})
        config = yaml.safe_load(self.config.read_text())
        config['labels'] = {'Work': '#2563EB', 'Finance': '#15803D'}
        self.config.write_text(yaml.safe_dump(config))
        settings = Settings(self.config)
        self.assertEqual(set(settings.labels), {'Work', 'Finance'})
        self.assertEqual(settings.label_colors, config['labels'])
        config['labels']['Work'] = 'wrong'
        self.config.write_text(yaml.safe_dump(config))
        with self.assertRaisesRegex(ValueError, 'Label colors'):
            Settings(self.config)

    def test_safe_filename_strips_path_and_control_chars(self):
        self.assertEqual(safe_filename('..\\mail/notes\n.txt'), 'notes_.txt')
        self.assertEqual(safe_filename('../..'), 'attachment')

    def test_attachment_previews_render_only_allowlisted_html(self):
        markup = ('<head><meta http-equiv="refresh" content="0;url=https://example.com/"></head>'
                  '<h2 style="color:red" onclick="alert(1)">Отчёт</h2><p><strong>Notes</strong> &lt;ok&gt;'
                  '<a href="javascript:alert(1)">link</a><img src="https://example.com/a.png">'
                  '<iframe src="https://example.com/"></iframe><script>alert(1)</script></p>')
        raw = markup.encode('cp1251')
        expected = '<h2>Отчёт</h2><p><strong>Notes</strong> &lt;ok&gt;link</p>'.encode()
        for name, mime in (('report.dat', 'text/html'), ('report.dat', 'application/xhtml+xml'),
                           ('statement.html', 'application/x-download'), ('report.HTML', 'text/plain'),
                           ('report.htm', 'application/octet-stream'), ('report.xhtml', 'application/xml')):
            with self.subTest(name=name, mime=mime):
                self.assertEqual(render_preview(Attachment(name, mime, raw, 'windows-1251'), self.settings, 1),
                                 (expected, 'text/plain; charset=utf-8', None))
        self.assertEqual(render_preview(Attachment('report.txt', 'application/octet-stream', raw, 'windows-1251'),
                                        self.settings, 1), (markup.encode(), 'text/plain; charset=utf-8', None))

    @patch.dict('sys.modules', {'webview': Mock(FileDialog=Mock(SAVE=30))})
    @patch('mailui.attachments.download_directory')
    def test_native_save_handles_cancel_and_never_overwrites(self, directory):
        self.ingest('INBOX', 1, 'Attachment', 1, pdf=True)
        mid = self.id('Attachment')
        directory.return_value = str(self.path)
        window = Mock()
        window.create_file_dialog.return_value = None
        self.assertEqual(save_attachment(window, self.store, mid, 0), {'saved': False})
        target = self.path / 'Document.pdf'
        window.create_file_dialog.return_value = (str(target),)
        self.assertEqual(save_attachment(window, self.store, mid, 0), {'saved': True})
        self.assertEqual(target.read_bytes(), b'%PDF-1.7 placeholder')
        target.write_bytes(b'leave this unchanged')
        self.assertIn('already exists', save_attachment(window, self.store, mid, 0)['error'])
        self.assertEqual(target.read_bytes(), b'leave this unchanged')
        window.create_file_dialog.assert_called_with(30, directory=str(self.path), save_filename='Document.pdf')


class ServicesTests(Fixture):
    @patch.dict('os.environ', {'NO_PROXY': '', 'no_proxy': ''})
    def test_google_account_verification_uses_connect_tunnel(self):
        received = []

        class Proxy(BaseHTTPRequestHandler):
            def do_CONNECT(self):
                received.append((self.path, self.headers.get('Authorization')))
                self.send_error(502)

            def log_message(self, *_):
                pass

        with HTTPServer(('127.0.0.1', 0), Proxy) as server:
            server.timeout = 3
            thread = threading.Thread(target=server.handle_request, daemon=True)
            thread.start()
            req = Request(USERINFO_URL, headers={'Authorization': 'Bearer private-test-token'})
            with self.assertRaisesRegex(GmailTokenError, 'Could not read Google’s response for account verification') as exc:
                google_json(req, 'account verification', proxy=f'http://127.0.0.1:{server.server_port}')
            thread.join(4)
        self.assertEqual(received, [('openidconnect.googleapis.com:443', None)])
        self.assertNotIn('private-test-token', str(exc.exception))

    def test_manual_sync_wakes_worker_and_coalesces_requests(self):
        workers = Workers(self.settings, self.store)
        first, second, third = (threading.Event() for _ in range(3))
        release = threading.Event()
        waiting = threading.Event()
        wait = workers.poll_wake.wait

        def wait_for_poll(timeout):
            waiting.set()
            return wait(timeout)

        workers.poll_wake.wait = wait_for_poll

        def run_once():
            if not first.is_set():
                first.set()
            elif not second.is_set():
                second.set()
                release.wait(5)
            else:
                third.set()

        workers.run_sync = Mock(side_effect=run_once)
        thread = threading.Thread(target=workers._poll, daemon=True)
        workers.threads.append(thread)
        thread.start()
        try:
            self.assertTrue(first.wait(2))
            self.assertTrue(waiting.wait(2))
            scheduled = workers.sync_status()
            self.assertFalse(scheduled['sync_busy'])
            self.assertEqual(scheduled['sync_interval_seconds'], self.settings.poll)
            self.assertGreater(scheduled['sync_in_seconds'], 0)
            self.assertLessEqual(scheduled['sync_in_seconds'], self.settings.poll)
            workers.sync_soon()
            self.assertTrue(second.wait(2))
            self.assertTrue(workers.sync_status()['sync_busy'])
            self.assertIsNone(workers.sync_status()['sync_in_seconds'])
            workers.sync_soon()
            workers.sync_soon()
            self.assertEqual(workers.run_sync.call_count, 2)
            release.set()
            self.assertTrue(third.wait(2))
            self.assertEqual(workers.run_sync.call_count, 3)
        finally:
            release.set()
            workers.close()
        self.assertFalse(thread.is_alive())

    @patch('mailui.services.IMAPClient')
    @patch('mailui.gmail.build_opener')
    def test_gmail_temporary_access_token_never_attempts_refresh(self, opener, imap):
        config = yaml.safe_load(self.config.read_text())
        config['imap'] = {'host': 'imap.gmail.com', 'username': 'me@gmail.com',
                          'auth': 'gmail_access_token', 'folders': [], 'oauth': {'access_token': 'temporary-token'}}
        self.config.write_text(yaml.safe_dump(config))
        workers = Workers(Settings(self.config), self.store)
        self.assertTrue(workers.run_sync())
        connection = imap.return_value.__enter__.return_value
        connection.oauth2_login.assert_called_once_with('me@gmail.com', 'temporary-token')
        connection.login.assert_not_called()
        opener.assert_not_called()
        self.assertEqual(imap.call_args.kwargs['ssl_context'].verify_mode, ssl.CERT_REQUIRED)
        connection.oauth2_login.side_effect = LoginError('temporary-token')
        with self.assertLogs('mailui.imap', level='WARNING') as logs:
            self.assertFalse(workers.run_sync())
        self.assertIn('replace an expired token', logs.output[0])
        self.assertNotIn('temporary-token', logs.output[0])
        config['imap']['oauth']['access_token'] = 'Bearer temporary-token'
        self.config.write_text(yaml.safe_dump(config))
        with self.assertRaisesRegex(ValueError, 'imap.oauth.access_token'):
            Settings(self.config)

    @patch('mailui.services.IMAPClient')
    @patch('mailui.gmail.build_opener')
    def test_gmail_refresh_and_xoauth2(self, opener, imap):
        config = yaml.safe_load(self.config.read_text())
        credentials = {'client_id': 'test-client', 'client_secret': 'test-secret', 'refresh_token': 'test-refresh'}
        config['imap'] = {'host': 'imap.gmail.com', 'username': 'me@gmail.com', 'auth': 'gmail_oauth2',
                          'folders': [], 'oauth': {**credentials, 'proxy': 'http://proxy.example.org:8080'}}
        self.config.write_text(yaml.safe_dump(config))
        settings = Settings(self.config)
        workers = Workers(settings, self.store)
        http = opener.return_value
        http.open.side_effect = lambda *_args, **_kwargs: BytesIO(
            b'{"access_token":"test-access","token_type":"Bearer","expires_in":3600}')
        connection = imap.return_value.__enter__.return_value
        workers.poll_once()
        workers.poll_once()
        self.assertEqual(http.open.call_count, 1)
        request = http.open.call_args.args[0]
        self.assertEqual(request.full_url, TOKEN_URL)
        self.assertEqual(opener.call_args.args[1].proxies, {'https': 'http://proxy.example.org:8080'})
        self.assertEqual(parse_qs(request.data.decode()), {'grant_type': ['refresh_token'],
                         **{key: [value] for key, value in credentials.items()}})
        connection.oauth2_login.assert_called_with('me@gmail.com', 'test-access')
        connection.login.assert_not_called()
        self.assertEqual(imap.call_args.kwargs['ssl_context'].verify_mode, ssl.CERT_REQUIRED)
        connection.oauth2_login.side_effect = ValueError('test-access')
        with self.assertLogs('mailui.imap', level='DEBUG') as captured:
            self.assertFalse(workers.run_sync())
        self.assertNotIn('test-access', '\n'.join(captured.output))
        connection.oauth2_login.side_effect = None
        self.assertTrue(workers.run_sync())
        self.assertEqual(http.open.call_count, 2)
        config['imap']['ignore_ssl_errors'] = True
        self.config.write_text(yaml.safe_dump(config))
        with self.assertRaisesRegex(ValueError, 'certificate verification enabled'):
            Settings(self.config)

    def gmail_smtp_config(self):
        config = yaml.safe_load(self.config.read_text())
        config['imap'] = {'host': 'imap.gmail.com', 'username': 'me@gmail.com', 'auth': 'gmail_oauth2',
                          'folders': [], 'oauth': {'client_id': 'id', 'client_secret': 'secret'}}
        config['smtp'] = {'auth': 'gmail_oauth2'}
        return config

    def test_gmail_smtp_requires_google_tls_and_same_account(self):
        config = self.gmail_smtp_config()
        self.config.write_text(yaml.safe_dump(config))
        smtp = Settings(self.config).smtp
        self.assertEqual((smtp['host'], smtp['port'], smtp['tls']), ('smtp.gmail.com', 587, 'starttls'))
        self.assertEqual(smtp['from_address'], 'me@gmail.com')
        for change in ({'host': 'another.example.org'}, {'port': 25}, {'ignore_ssl_errors': True},
                       {'username': 'different@gmail.com'}, {'tls': 'ssl', 'port': 587}):
            config['smtp'] = {'auth': 'gmail_oauth2', **change}
            self.config.write_text(yaml.safe_dump(config))
            with self.assertRaises(ValueError):
                Settings(self.config)
        config['smtp'] = {'auth': 'gmail_oauth2', 'tls': 'ssl'}
        self.config.write_text(yaml.safe_dump(config))
        self.assertEqual(Settings(self.config).smtp['port'], 465)
        config['imap'] = {'host': 'imap.example.org', 'username': 'me@example.org', 'password': 'secret'}
        self.config.write_text(yaml.safe_dump(config))
        with self.assertRaisesRegex(ValueError, 'requires imap.auth'):
            Settings(self.config)

    @patch('mailui.services.smtplib.SMTP')
    @patch('mailui.services.IMAPClient')
    @patch('mailui.gmail.build_opener')
    def test_smtp_shares_gmail_token_and_authenticates_after_tls(self, opener, imap, smtp):
        config = self.gmail_smtp_config()
        self.config.write_text(yaml.safe_dump(config))
        settings = Settings(self.config)
        workers = Workers(settings, self.store)
        data = {'to': 'recipient@example.org', 'subject': 'OAuth send'}
        with self.assertRaisesRegex(GmailTokenError, 'Connect Gmail'):
            smtp_send(settings, self.store, data, workers.gmail_credentials())
        smtp.assert_not_called()
        opener.assert_not_called()
        settings.save_gmail_refresh_token('refresh-token')
        opener.return_value.open.side_effect = lambda *_a, **_kw: BytesIO(
            b'{"access_token":"access-token","token_type":"Bearer","expires_in":3600}')
        workers.poll_once()
        connection = smtp.return_value
        connection.send_message.return_value = {}
        self.assertTrue(smtp_send(settings, self.store, data, workers.gmail_credentials())['sent'])
        self.assertEqual(opener.return_value.open.call_count, 1)
        imap.return_value.__enter__.return_value.oauth2_login.assert_called_once_with('me@gmail.com', 'access-token')
        smtp.assert_called_once_with('smtp.gmail.com', 587, timeout=30)
        self.assertEqual([call[0] for call in connection.method_calls],
                         ['starttls', 'ehlo_or_helo_if_needed', 'auth', 'send_message', 'close'])
        context = connection.starttls.call_args.kwargs['context']
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        mechanism, challenge = connection.auth.call_args.args
        self.assertEqual(mechanism, 'XOAUTH2')
        self.assertEqual(challenge(), 'user=me@gmail.com\x01auth=Bearer access-token\x01\x01')
        self.assertEqual(challenge(b'error'), '')
        self.assertEqual(self.subjects('sent'), ['OAuth send'])
        connection.send_message.reset_mock()
        connection.auth.side_effect = smtplib.SMTPAuthenticationError(535, b'private server response')
        with self.assertRaisesRegex(GmailTokenError, 'rejected SMTP authorization') as rejected:
            smtp_send(settings, self.store, data, workers.gmail_credentials())
        self.assertNotIn('private server response', str(rejected.exception))
        connection.send_message.assert_not_called()
        self.assertEqual(self.subjects('sent'), ['OAuth send'])
        self.assertIsNone(workers.gmail_credentials().token)

    def test_application_log_level_from_yaml(self):
        self.assertEqual(self.settings.log_level, 'INFO')
        config = yaml.safe_load(self.config.read_text())
        config['logging'] = {'level': 'debug'}
        self.config.write_text(yaml.safe_dump(config))
        self.assertEqual(Settings(self.config).log_level, 'DEBUG')
        self.assertEqual(Settings(self.config).imap_log_level, 'WARNING')
        config['logging']['level'] = 'invalid'
        self.config.write_text(yaml.safe_dump(config))
        with self.assertRaisesRegex(ValueError, 'logging.level'):
            Settings(self.config)

    def test_imap_log_level_from_yaml(self):
        self.assertEqual(self.settings.imap_log_level, 'WARNING')
        config = yaml.safe_load(self.config.read_text())
        config['imap']['log_level'] = 'debug'
        self.config.write_text(yaml.safe_dump(config))
        self.assertEqual(Settings(self.config).imap_log_level, 'DEBUG')
        config['imap']['log_level'] = 'invalid'
        self.config.write_text(yaml.safe_dump(config))
        with self.assertRaisesRegex(ValueError, 'imap.log_level'):
            Settings(self.config)

    @patch('mailui.services.IMAPClient')
    def test_imap_failure_identifies_stage_without_leaking_payload(self, imap):
        connection = imap.return_value.__enter__.return_value
        connection.select_folder.return_value = {b'EXISTS': 1, b'UIDVALIDITY': 3}
        connection.fetch.side_effect = [ValueError('sensitive server reply'), {1: {b'UID': 4}}, {}]
        workers = Workers(self.settings, self.store)
        with self.assertLogs('mailui.imap', level='DEBUG') as captured:
            self.assertFalse(workers.run_sync())
        logs = '\n'.join(captured.output)
        self.assertIn("Folder 'INBOX' failed during UID window fetch (ValueError)", logs)
        self.assertIn('Failure stack: services.py:', logs)
        self.assertIn("Folder 'Archive': window=1 new=1 known=0", logs)
        self.assertNotIn('sensitive server reply', logs)
        self.assertNotIn('imap-secret', logs)
        self.assertIn('UID window fetch', workers.status['sync_error'])

    def test_tls_verification_requires_explicit_boolean_opt_out(self):
        self.assertFalse(self.settings.imap['ignore_ssl_errors'])
        self.assertFalse(self.settings.smtp['ignore_ssl_errors'])
        config = yaml.safe_load(self.config.read_text())
        config['imap']['ignore_ssl_errors'] = 'true'
        self.config.write_text(yaml.safe_dump(config))
        with self.assertRaisesRegex(ValueError, 'imap.ignore_ssl_errors'):
            Settings(self.config)

    @patch('mailui.services.smtplib.SMTP_SSL')
    @patch('mailui.services.IMAPClient')
    def test_tls_opt_out_reaches_each_service(self, imap, smtp):
        config = yaml.safe_load(self.config.read_text())
        config['imap'].update(ignore_ssl_errors=True, tls='starttls', folders=[])
        config['smtp'].update(ignore_ssl_errors=True, tls='ssl')
        self.config.write_text(yaml.safe_dump(config))
        settings = Settings(self.config)
        Workers(settings, self.store).poll_once()
        connection = imap.return_value.__enter__.return_value
        context = connection.starttls.call_args.args[0]
        self.assertIs(context, imap.call_args.kwargs['ssl_context'])
        self.assertEqual(context.verify_mode, ssl.CERT_NONE)
        self.assertFalse(context.check_hostname)
        smtp.return_value.send_message.return_value = {}
        smtp_send(settings, self.store, {'to': 'bob@example.org', 'body': 'hello'})
        context = smtp.call_args.kwargs['context']
        self.assertEqual(context.verify_mode, ssl.CERT_NONE)
        self.assertFalse(context.check_hostname)

    @patch('mailui.services.IMAPClient')
    def test_imap_uses_read_only_and_peek_and_retains_server_deletions(self, imap):
        self.settings.folders = ['INBOX']
        self.settings.sync_limit = 2
        connection = imap.return_value.__enter__.return_value
        connection.select_folder.return_value = {b'EXISTS': 200, b'UIDVALIDITY': 3}
        connection.fetch.side_effect = [
            {199: {b'UID': 203}, 200: {b'UID': 204}},
            {203: {b'BODY[]': mail('one'), b'INTERNALDATE': datetime(2026, 1, 1, tzinfo=UTC)},
             204: {b'BODY[]': mail('two'), b'INTERNALDATE': datetime(2026, 1, 2, tzinfo=UTC)}},
            {199: {b'UID': 204}},
        ]
        workers = Workers(self.settings, self.store)
        workers.poll_once()
        self.assertEqual(self.subjects(), ['two', 'one'])
        mid = self.id('one')
        self.store.change(mid, {'action': 'read', 'value': True})
        self.assertTrue(self.store.list()[1]['is_read'])
        self.assertEqual(self.store.pending_imap_reads('INBOX'), [])
        workers.poll_once()
        self.assertEqual(self.subjects(), ['two', 'one'])
        context = imap.call_args.kwargs['ssl_context']
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        connection.select_folder.assert_called_with('INBOX', readonly=True)
        self.assertEqual(connection.fetch.call_args_list[0].args, ([199, 200], ['UID']))
        self.assertEqual(connection.fetch.call_args_list[1].args, ([203, 204], ['INTERNALDATE', 'BODY.PEEK[]']))
        self.assertEqual({c[0] for c in connection.method_calls}, {'login', 'select_folder', 'fetch'})

    def test_imap_read_status_requires_boolean_opt_in(self):
        self.assertFalse(self.settings.update_read_status)
        config = yaml.safe_load(self.config.read_text())
        config['imap']['update_read_status'] = True
        self.config.write_text(yaml.safe_dump(config))
        self.assertTrue(Settings(self.config).update_read_status)
        config['imap']['update_read_status'] = 'true'
        self.config.write_text(yaml.safe_dump(config))
        with self.assertRaisesRegex(ValueError, 'imap.update_read_status'):
            Settings(self.config)

    @patch('mailui.services.IMAPClient')
    def test_imap_pushes_read_and_unread_for_known_copies(self, imap):
        self.settings.update_read_status = True
        self.ingest('INBOX', 10, 'shared', 10)
        self.ingest('Archive', 20, 'shared', 10)
        mid = self.id('shared')
        connection = imap.return_value.__enter__.return_value
        connection.select_folder.return_value = {b'EXISTS': 1, b'UIDVALIDITY': 1}
        connection.fetch.side_effect = [{1: {b'UID': uid}} for uid in (10, 20, 10, 20, 10, 20)]
        workers = Workers(self.settings, self.store)

        self.store.change(mid, {'action': 'read', 'value': True})
        self.assertTrue(workers.run_sync())
        self.assertEqual([c.args for c in connection.add_flags.call_args_list], [([10], [b'\\Seen']), ([20], [b'\\Seen'])])
        self.assertTrue(all(c.kwargs == {'silent': True} for c in connection.add_flags.call_args_list))
        self.assertEqual([c.kwargs['readonly'] for c in connection.select_folder.call_args_list], [True, False, True, False])
        connection.remove_flags.assert_not_called()

        self.store.change(mid, {'action': 'read', 'value': False})
        self.assertTrue(workers.run_sync())
        self.assertEqual([c.args for c in connection.remove_flags.call_args_list], [([10], [b'\\Seen']), ([20], [b'\\Seen'])])
        self.assertTrue(workers.run_sync())
        self.assertEqual(connection.add_flags.call_count, 2)
        self.assertEqual(connection.remove_flags.call_count, 2)

    @patch('mailui.services.IMAPClient')
    def test_imap_retries_failed_reads_and_drops_stale_uids(self, imap):
        self.settings.update_read_status = True
        self.settings.folders = ['INBOX']
        self.ingest('INBOX', 10, 'original', 10)
        self.store.change(self.id('original'), {'action': 'read', 'value': True})
        connection = imap.return_value.__enter__.return_value
        connection.select_folder.return_value = {b'EXISTS': 1, b'UIDVALIDITY': 1}
        connection.fetch.return_value = {1: {b'UID': 10}}
        connection.add_flags.side_effect = OSError('temporary error')
        with self.assertLogs('mailui.imap', level='WARNING'):
            self.assertFalse(Workers(self.settings, self.store).run_sync())

        store = Store(self.settings)
        self.assertEqual(store.pending_imap_reads('INBOX'), [(1, 10, 1)])
        connection.add_flags.side_effect = None
        workers = Workers(self.settings, store)
        self.assertTrue(workers.run_sync())
        self.assertEqual(connection.add_flags.call_count, 2)

        store.change(self.id('original'), {'action': 'read', 'value': False})
        connection.select_folder.return_value = {b'EXISTS': 1, b'UIDVALIDITY': 2}
        connection.fetch.side_effect = [
            {1: {b'UID': 10}},
            {10: {b'BODY[]': mail('replacement'), b'INTERNALDATE': datetime(2026, 1, 1, tzinfo=UTC)}},
        ]
        self.assertTrue(workers.run_sync())
        connection.remove_flags.assert_not_called()
        self.assertEqual(store.pending_imap_reads('INBOX'), [])

    def test_imap_relinks_legacy_seen_uids_without_reimporting(self):
        self.ingest('INBOX', 10, 'original', 10)
        mid = self.id('original')
        with self.store.transaction(write=True) as db:
            db.execute('DROP TABLE imap_messages')
        self.settings.update_read_status = True
        self.store = Store(self.settings)
        self.assertEqual(self.store.missing('INBOX', 1, [10]), [10])
        self.ingest('INBOX', 10, 'original', 20)
        self.assertEqual(self.store.list()[0]['date'], 10)
        self.assertEqual(self.store.missing('INBOX', 1, [10]), [])
        self.store.change(mid, {'action': 'read', 'value': True})
        self.assertEqual(self.store.pending_imap_reads('INBOX'), [(1, 10, 1)])

    @patch('mailui.services.smtplib.SMTP')
    def test_send_and_forward_attachments(self, smtp):
        self.ingest('INBOX', 1, 'original', 1, pdf=True)
        mid = self.id('original')
        defaults = compose_defaults(self.store, 'me@example.org', mid, 'reply-all')
        self.assertEqual(defaults['to'], 'reply@example.org')
        self.assertEqual(defaults['cc'], 'Bob <bob@example.org>')
        connection = smtp.return_value
        connection.send_message.return_value = {}
        data = {'to': 'bob@example.org', 'bcc': 'hidden@example.org', 'subject': 'Fwd: original', 'body': 'See attached.',
                'mode': 'forward', 'original': mid,
                'attachments': [{'name': 'note.txt', 'mime': 'text/plain', 'data': base64.b64encode(b'hello').decode()}]}
        self.assertTrue(smtp_send(self.settings, self.store, data)['sent'])
        connection.starttls.assert_called_once()
        context = connection.starttls.call_args.kwargs['context']
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        connection.login.assert_called_once_with('me@example.org', 'smtp-secret')
        connection.send_message.assert_called_once()
        sent = self.store.list('sent')[0]
        self.assertEqual(sent['subject'], 'Fwd: original')
        self.assertEqual([a.name for a in parse(self.store.raw(sent['id']))[1]], ['note.txt', 'Document.pdf'])

    @unittest.skipUnless(all(shutil.which(p) for p in ('tesseract', 'pdftoppm', 'pdftotext', 'pdfinfo')), 'Debian OCR tools not installed')
    def test_real_scanned_pdf_ocr_en_ru(self):
        from PIL import Image, ImageDraw, ImageFont
        languages = subprocess.check_output(['tesseract', '--list-langs'], text=True).splitlines()
        font_path = Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')
        if not {'rus', 'eng'} <= set(languages) or not font_path.exists():
            self.skipTest('Both language packs and DejaVu Sans are needed for this test')
        image = Image.new('RGB', (1100, 500), 'white')
        draw = ImageDraw.Draw(image)
        draw.text((80, 80), 'VACATION\nОТПУСК', fill='black', font=ImageFont.truetype(str(font_path), 90))
        pdf = self.path / 'scanned.pdf'
        image.save(pdf, 'PDF')
        message = EmailMessage()
        message['Subject'] = 'Scanned document'
        message.set_content('See attached.')
        message.add_attachment(pdf.read_bytes(), maintype='application', subtype='pdf', filename='scan.pdf')
        self.store.ingest('INBOX', 1, [(1, message.as_bytes(), 1)])
        self.settings.save_search('Russian PDFs', 'отпуск')
        self.assertFalse(self.store.list(query=self.settings.searches()['Russian PDFs']))
        with self.assertLogs('mailui.ocr', level='DEBUG') as capture:
            text, failed = extract_pdf(pdf.read_bytes(), self.settings, threading.Event())
        self.assertFalse(failed)
        self.assertIn('PDF page 1: rendering for OCR (rus+eng)', '\n'.join(capture.output))
        self.assertIn('PDF page 1: OCR completed', '\n'.join(capture.output))
        self.assertNotIn('ОТПУСК', '\n'.join(capture.output))
        mid, ordinal = self.store.next_ocr()
        self.store.finish_ocr(mid, ordinal, text, failed)
        self.assertEqual(self.subjects(query='vacation отпуск'), ['Scanned document'])
        self.assertEqual(self.subjects(query=self.settings.searches()['Russian PDFs']), ['Scanned document'])


class HTTPTests(Fixture):
    @staticmethod
    def stop_server():
        cherrypy.engine.exit()
        # Recreate Cheroot's stopped listener on the next test's ephemeral port.
        cherrypy.server.httpserver = None

    @patch('webbrowser.open', return_value=False)
    @patch('mailui.gmail.build_opener')
    def test_connect_gmail_with_loopback_callback(self, opener, browser):
        config = yaml.safe_load(self.config.read_text())
        config['imap'] = {'host': 'imap.gmail.com', 'username': 'me@gmail.com', 'auth': 'gmail_oauth2',
                          'oauth': {'client_id': 'desktop-id', 'client_secret': 'desktop-secret',
                                    'proxy': 'http://proxy.example.org:8080'}}
        self.config.write_text(yaml.safe_dump(config))
        settings = Settings(self.config)
        workers = Workers(settings, self.store)
        self.assertFalse(workers.run_sync())
        opener.assert_not_called()
        frontend = self.path / 'frontend'
        frontend.mkdir()
        (frontend / 'index.html').write_text('<head></head>')
        root = Root(settings, self.store, workers, frontend)
        url = start_server(root)
        self.addCleanup(self.stop_server)
        open_local = build_opener(ProxyHandler({})).open
        headers = {'X-Mail-Token': root.token, 'Content-Type': 'application/json'}
        body = b'{"action":"connect-gmail"}'

        def begin():
            with open_local(Request(url + 'api/change', data=body, headers=headers), timeout=5) as response:
                result = json.load(response)
            self.assertTrue(result['gmail']['pending'])
            authorization = urlsplit(result['authorization_url'])
            self.assertEqual(authorization.netloc, 'accounts.google.com')
            params = {key: values[0] for key, values in parse_qs(authorization.query).items()}
            self.assertEqual(params['redirect_uri'], url + 'gmail_callback')
            self.assertEqual(params['code_challenge_method'], 'S256')
            self.assertNotIn('desktop-secret', authorization.query)
            return params

        def callback(state, **values):
            query = urlencode({'state': state, **values})
            with open_local(url + 'gmail_callback?' + query, timeout=5) as response:
                return response.read(), response.url

        with self.assertRaises(HTTPError) as denied:
            open_local(Request(url + 'api/change', data=body, headers={'Content-Type': 'application/json'}), timeout=5)
        with denied.exception as response:
            self.assertEqual(response.code, 403)
        browser.assert_not_called()
        params = begin()
        self.assertIn(b'did not complete', callback('forged', code='unused')[0])
        opener.assert_not_called()
        self.assertIn(b'did not complete', callback(params['state'], error='access_denied')[0])
        opener.assert_not_called()

        email = 'other@gmail.com'

        def google(req, timeout):
            if req.full_url == TOKEN_URL:
                form = parse_qs(req.data.decode())
                self.assertEqual(form['redirect_uri'], [params['redirect_uri']])
                self.assertEqual(form['grant_type'], ['authorization_code'])
                verifier = form['code_verifier'][0]
                challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
                self.assertEqual(challenge, params['code_challenge'])
                result = {'access_token': 'short-lived', 'refresh_token': 'saved-refresh',
                          'scope': f'openid email {MAIL_SCOPE}', 'token_type': 'Bearer'}
            else:
                self.assertEqual(req.full_url, USERINFO_URL)
                self.assertEqual(req.get_header('Authorization'), 'Bearer short-lived')
                result = {'email': email, 'email_verified': True}
            return BytesIO(json.dumps(result).encode())

        opener.return_value.open.side_effect = google
        params = begin()
        self.assertIn(b'did not complete', callback(params['state'], code='wrong-account')[0])
        self.assertNotIn('refresh_token', settings.imap['oauth'])
        self.assertIn('different account', root.api.gmail.status()['error'])
        email = 'ME@gmail.com'
        params = begin()
        result, final_url = callback(params['state'], code='one-time-code', authuser='0')
        self.assertIn(b'Gmail connected.', result)
        self.assertNotIn('one-time-code', final_url)
        self.assertEqual(Settings(self.config).imap['oauth']['refresh_token'], 'saved-refresh')
        self.assertEqual(Settings(self.config).imap['oauth']['proxy'], 'http://proxy.example.org:8080')
        self.assertEqual(len(opener.call_args_list), 4)
        for call in opener.call_args_list:
            self.assertEqual(call.args[1].proxies, {'https': 'http://proxy.example.org:8080'})
        self.assertEqual(Settings(self.config).data['unknown_option'], 'preserved')
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)
        self.assertTrue(workers.poll_wake.is_set())
        self.assertIn(b'did not complete', callback(params['state'], code='replay')[0])
        with open_local(Request(url + 'api/data', headers=headers), timeout=5) as response:
            payload = json.load(response)
        self.assertEqual(payload['gmail'], {'connected': True, 'pending': False, 'error': ''})
        self.assertNotIn('saved-refresh', str(payload))
        browser.assert_not_called()  # Headless mode supplies the link without opening a browser.

    def test_loopback_ui_search_folders_and_local_actions(self):
        frontend = self.path / 'frontend'
        frontend.mkdir()
        (frontend / 'index.html').write_text('<html><head></head><body></body></html>')
        self.ingest('INBOX', 1, 'Holiday', 10, pdf=True)
        earlier = EmailMessage()
        earlier['Subject'] = 'Earlier'
        earlier['X-Private'] = 'Private-HDR-123'
        earlier['Authentication-Results'] = 'from-sender.example.org; dmarc=pass'
        earlier.set_content('Body')
        earlier.add_attachment(b'<p><b>Attachment</b></p><script>not active</script>',
                               maintype='application', subtype='x-download', filename='statement.html')
        self.store.ingest('INBOX', 1, [(2, earlier.as_bytes(), 1)])
        mid = self.id('Holiday')
        earlier_id = self.id('Earlier')
        root = Root(self.settings, self.store, Workers(self.settings, self.store), frontend)
        url = start_server(root, host='127.0.0.2')
        self.assertTrue(url.startswith('http://127.0.0.2:'))
        self.addCleanup(self.stop_server)
        open_local = build_opener(ProxyHandler({})).open
        with open_local(url, timeout=5) as response:
            self.assertIn(root.token.encode(), response.read())
            self.assertIn("default-src 'none'", response.headers['Content-Security-Policy'])
        for request in ('api/data', 'api/storage_stats', Request(url + 'api/data', headers={'Origin': 'https://example.org', 'X-Mail-Token': root.token}),
                        Request(url, headers={'Host': 'external.example.org'})):
            with self.assertRaises(HTTPError) as denied:
                open_local(url + request if isinstance(request, str) else request, timeout=5)
            denied.exception.close()
            self.assertEqual(denied.exception.code, 403)

        def api(path, payload=None):
            body = None if payload is None else json.dumps(payload).encode()
            headers = {'X-Mail-Token': root.token, 'Content-Type': 'application/json'}
            with open_local(Request(url + 'api/' + path, data=body, headers=headers), timeout=5) as response:
                return json.load(response)

        data = api('data')
        self.assertEqual(api('storage_stats')['all']['attachment_count'], 2)
        self.assertNotIn('password', str(data))
        self.assertEqual(data['messages'][0]['subject'], 'Holiday')
        self.assertEqual(data['total_messages'], 2)
        self.assertEqual(data['page_size'], 100)
        self.assertEqual(api('data?view=starred')['unread']['all'], 2)
        self.assertFalse(data['has_more'])
        self.assertFalse(data['sync_busy'])
        self.assertEqual(api('change', {'action': 'read', 'id': mid, 'value': True}), {})
        self.assertFalse(api('data')['sync_busy'])
        self.settings.update_read_status = True
        self.assertEqual(api('change', {'action': 'read', 'id': mid, 'value': False}), {})
        self.assertTrue(api('data')['sync_busy'])
        self.assertEqual(api('change', {'action': 'sync-now'}), {'queued': True})
        self.assertTrue(api('data')['sync_busy'])
        self.assertEqual(api('data?offset=100')['total_messages'], 2)
        self.assertEqual(api(f'data?id={mid}')['attachments'][0]['preview'], 'pdf')
        self.assertEqual(api(f'data?id={earlier_id}')['attachments'][0]['preview'], 'html')
        url_preview = url + f'api/preview?id={earlier_id}&ordinal=0'
        with self.assertRaises(HTTPError) as denied:
            open_local(url_preview, timeout=5)
        denied.exception.close()
        self.assertEqual(denied.exception.code, 403)
        headers = {'X-Mail-Token': root.token}
        with open_local(Request(url_preview, headers=headers), timeout=5) as response:
            self.assertEqual(response.headers.get_content_type(), 'text/plain')
            self.assertEqual(response.read(), b'<p><b>Attachment</b></p>')
        with self.assertRaises(HTTPError) as bad_page:
            open_local(Request(url_preview + '&page=2', headers=headers), timeout=5)
        with bad_page.exception as response:
            self.assertEqual(response.code, 422)
            self.assertIn('no additional pages', json.load(response)['error'])
        attachment = Request(url + f'api/attachment?id={mid}&ordinal=0', headers={'X-Mail-Token': root.token})
        with open_local(attachment, timeout=5) as response:
            self.assertEqual(response.read(), b'%PDF-1.7 placeholder')
        self.assertEqual(data['ui'], {'mail_list_percent': 54, 'mail_list_height_percent': 45,
                                      'mail_layout': 'side_by_side', 'compact_list': False, 'threaded': False, 'sort_column': 'date',
                                      'sort_order': 'desc', 'collapsed_sections': []})
        with self.assertLogs('mailui.actions', level='DEBUG') as captured:
            headers_text = api(f'data?id={earlier_id}&mode=headers')['headers']
            api('change', {'action': 'star', 'id': earlier_id, 'value': True})
            api('change', {'action': 'labels', 'id': earlier_id, 'value': ['Finance']})
        self.assertIn('X-Private: Private-HDR-123', headers_text)
        report = api(f'data?id={earlier_id}&mode=authentication')
        self.assertFalse(report['trusted'])
        self.assertEqual(report['results'], {'dmarc': ['pass']})
        self.assertNotIn('not active', headers_text)
        logs = '\n'.join(captured.output)
        self.assertIn('Opened message headers', logs)
        self.assertIn('action=star', logs)
        self.assertIn('action=labels', logs)
        self.assertNotIn('Private-HDR-123', logs)
        self.assertNotIn('Finance', logs)
        self.assertEqual(api('data?order=asc')['messages'][0]['subject'], 'Earlier')
        self.assertEqual(api('data?order=asc&offset=1')['messages'][0]['subject'], 'Holiday')
        self.assertEqual(api('data?sort=subject')['messages'][0]['subject'], 'Earlier')
        self.assertEqual(api('data?sort=subject&order=desc')['messages'][0]['subject'], 'Holiday')
        result = api('data?' + urlencode({'q': '(subject:ear OR subject:hol) NOT subject:hol'}))
        self.assertEqual(result['total_messages'], 1)
        self.assertEqual([record['subject'] for record in result['messages']], ['Earlier'])
        api('change', {'action': 'save-ui', 'preferences': {'mail_list_percent': 65, 'sort_column': 'subject', 'sort_order': 'asc'}})
        self.assertEqual(api('data')['messages'][0]['subject'], 'Earlier')
        api('change', {'action': 'save-ui', 'preferences': {'collapsed_sections': ['folders', 'labels']}})
        api('change', {'action': 'save-ui', 'preferences': {'mail_layout': 'stacked', 'mail_list_height_percent': 60,
                                                           'compact_list': True}})
        self.assertEqual(Settings(self.config).ui_preferences(), {'mail_list_percent': 65, 'mail_list_height_percent': 60,
                                                                  'mail_layout': 'stacked', 'compact_list': True, 'threaded': False, 'sort_column': 'subject',
                                                                  'sort_order': 'asc', 'collapsed_sections': ['folders', 'labels']})
        with self.assertRaisesRegex(ValueError, 'compact_list'):
            self.settings.save_ui({'compact_list': 'true'})
        self.assertEqual(api('data?threads=1')['messages'][0]['thread_count'], 1)
        self.assertEqual(api(f'data?id={mid}&mode=thread')['messages'][0]['id'], mid)
        self.assertTrue(api('change', {'action': 'save-ui', 'preferences': {'threaded': True}})['ui']['threaded'])
        self.assertIn('thread_id', api('data')['messages'][0])
        self.assertNotIn('thread_id', api('data?threads=0')['messages'][0])
        with self.assertRaisesRegex(ValueError, 'mail_layout'):
            self.settings.save_ui({'mail_layout': 'unknown'})
        with self.assertRaisesRegex(ValueError, 'mail_list_height_percent'):
            self.settings.save_ui({'mail_list_height_percent': 90})
        with self.assertRaisesRegex(ValueError, 'collapsed_sections'):
            self.settings.save_ui({'collapsed_sections': ['not-a-section']})
        self.assertEqual(Settings._ui_preferences({'date_order': 'asc'})['sort_order'], 'asc')
        self.assertEqual(yaml.safe_load(self.config.read_text())['unknown_option'], 'preserved')
        api('change', {'action': 'save-search', 'name': 'vacation', 'query': 'отпуск'})
        self.assertEqual(api('data?view=search&name=vacation')['messages'], [])
        self.store.finish_ocr(mid, 0, 'отпуск')
        self.assertEqual(api('data?view=search&name=vacation')['messages'][0]['id'], mid)
        api('change', {'action': 'delete', 'id': mid})
        self.assertEqual(api('data?view=search&name=vacation')['messages'], [])
        self.assertEqual(api('data?view=trash')['messages'][0]['id'], mid)
        api('change', {'action': 'restore', 'id': mid})
        self.assertEqual(api('data?view=search&name=vacation')['messages'][0]['id'], mid)
        api('change', {'action': 'save-search', 'name': 'other', 'query': 'earlier'})
        with self.assertRaises(HTTPError) as duplicate:
            api('change', {'action': 'save-search', 'original_name': 'vacation', 'name': 'other', 'query': 'отпуск'})
        with duplicate.exception as response:
            self.assertEqual(response.code, 400)
            self.assertIn('already exists', json.load(response)['error'])
        self.assertEqual(Settings(self.config).searches(), {'vacation': 'отпуск', 'other': 'earlier'})
        api('change', {'action': 'save-search', 'original_name': 'vacation', 'name': 'travel', 'query': 'отпуск'})
        self.assertEqual(Settings(self.config).searches(), {'travel': 'отпуск', 'other': 'earlier'})
        self.assertEqual(api('data?view=search&name=travel')['messages'][0]['id'], mid)
        api('change', {'action': 'save-search', 'original_name': 'travel', 'name': 'travel', 'query': 'from:alice'})
        self.assertEqual(Settings(self.config).searches()['travel'], 'from:alice')
        api('change', {'action': 'save-search', 'name': 'travel', 'query': None})
        self.assertNotIn('travel', Settings(self.config).searches())
        self.assertIn(mid, [row['id'] for row in api('data')['messages']])


if __name__ == '__main__':
    unittest.main()

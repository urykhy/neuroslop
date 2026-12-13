import base64
import logging
import os
import re
import smtplib
import ssl
import subprocess
import tempfile
import threading
import time
import traceback
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import formatdate, make_msgid
from pathlib import Path

import pytesseract
from imapclient import IMAPClient, SEEN
from imapclient.exceptions import LoginError
from PIL import Image

from .gmail import GmailAccessToken, GmailTokenError
from .message import parse


LOG = logging.getLogger(__name__)
IMAP_LOG = logging.getLogger('mailui.imap')
OCR_LOG = logging.getLogger('mailui.ocr')
MAX_UPLOAD = 24 * 1024 * 1024


def mail_tls_context(account):
    context = ssl.create_default_context()
    if account['ignore_ssl_errors']:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    return context


class SyncFailure(Exception):
    def __init__(self, stage, cause):
        self.stage = stage
        self.cause = cause
        super().__init__(stage)


def sync_step(stage, operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except Exception as exc:
        raise SyncFailure(stage, exc) from exc


def log_sync_failure(scope, failure):
    exc = failure.cause
    IMAP_LOG.warning('%s failed during %s (%s)%s', scope, failure.stage, type(exc).__name__,
                     f': {exc}' if isinstance(exc, GmailTokenError) else '')
    if IMAP_LOG.isEnabledFor(logging.DEBUG):
        # Raw exception messages and wire logs can contain credentials or email data.
        frames = traceback.extract_tb(exc.__traceback__)
        IMAP_LOG.debug('Failure stack: %s', ' -> '.join(
            f'{Path(frame.filename).name}:{frame.lineno} in {frame.name}' for frame in frames))


class Workers:
    def __init__(self, settings, store):
        self.settings = settings
        self.store = store
        self.stop = threading.Event()
        self.poll_wake = threading.Event()
        self.poll_lock = threading.Lock()
        self.poll_active = False
        self.next_poll_at = None
        self.threads = []
        self.status = {}
        self.gmail_token = None
        self.gmail_lock = threading.Lock()

    def gmail_credentials(self):
        with self.gmail_lock:
            credentials = self.settings.imap['oauth']
            if self.gmail_token is None or self.gmail_token.credentials is not credentials:
                self.gmail_token = GmailAccessToken(credentials)
            return self.gmail_token

    def start(self):
        for run in (self._poll, self._ocr):
            thread = threading.Thread(target=run, daemon=True)
            thread.start()
            self.threads.append(thread)

    def close(self):
        self.stop.set()
        self.poll_wake.set()
        for thread in self.threads:
            thread.join(timeout=1)

    def _poll(self):
        while True:
            with self.poll_lock:
                if self.stop.is_set():
                    return
                self.poll_wake.clear()
                self.poll_active = True
            try:
                self.run_sync()
            finally:
                with self.poll_lock:
                    self.poll_active = False
                    self.next_poll_at = time.monotonic() + self.settings.poll
            self.poll_wake.wait(max(0, self.next_poll_at - time.monotonic()))

    def sync_soon(self):
        with self.poll_lock:
            self.poll_wake.set()

    def sync_status(self):
        with self.poll_lock:
            busy = self.poll_active or self.poll_wake.is_set()
            remaining = None if busy or self.next_poll_at is None else max(0, self.next_poll_at - time.monotonic())
            return {**self.status, 'sync_busy': busy, 'sync_in_seconds': remaining,
                    'sync_interval_seconds': self.settings.poll}

    def run_sync(self):
        """Run one normal sync cycle; return whether every configured folder succeeded."""
        try:
            sync_step('local retention', self.store.maintain)
            if self.settings.imap['auth'] == 'gmail_oauth2' and not self.settings.imap['oauth'].get('refresh_token'):
                self.status = {'sync_error': 'Connect Gmail in Mailbox before syncing.'}
                return False
            self.poll_once()
        except Exception as exc:
            failure = exc if isinstance(exc, SyncFailure) else SyncFailure('poll', exc)
            log_sync_failure('IMAP sync', failure)
            self.status = {'sync_error': f'IMAP {failure.stage} failed ({type(failure.cause).__name__})'}
        return 'sync_error' not in self.status

    def poll_once(self):
        cfg = self.settings.imap
        context = sync_step('TLS setup', mail_tls_context, cfg)
        errors = []
        started = time.monotonic()
        IMAP_LOG.info('Starting IMAP poll: folders=%d window=%d TLS=%s certificate_verification=%s',
                      len(self.settings.folders), self.settings.sync_limit, cfg['tls'], not cfg['ignore_ssl_errors'])
        temporary_token = cfg['auth'] == 'gmail_access_token'
        access_token = None
        gmail = None
        if cfg['auth'] == 'gmail_oauth2':
            gmail = self.gmail_credentials()
            access_token = sync_step('Gmail token refresh', gmail.get)
        elif temporary_token:
            access_token = cfg['oauth']['access_token']
        client = sync_step('connection', IMAPClient, cfg['host'], port=cfg['port'], ssl=cfg['tls'] == 'ssl',
                           ssl_context=context, timeout=20)
        with client as client:
            if cfg['tls'] == 'starttls':
                sync_step('STARTTLS', client.starttls, context)
            if access_token is not None:
                try:
                    sync_step('Gmail XOAUTH2 authentication', client.oauth2_login, cfg['username'], access_token)
                except SyncFailure as failure:
                    if gmail:
                        gmail.invalidate(access_token)
                    if temporary_token and isinstance(failure.cause, LoginError):
                        raise SyncFailure(failure.stage, GmailTokenError(
                            'Gmail rejected the temporary token. Check the Gmail account and mail scope, or replace an expired token.')) from None
                    raise
            else:
                sync_step('authentication', client.login, cfg['username'], cfg['password'])
            IMAP_LOG.debug('IMAP authentication succeeded')
            client.normalise_times = False
            for folder in self.settings.folders:
                if self.stop.is_set():
                    break
                try:
                    self._poll_folder(client, folder)
                    if self.settings.update_read_status and not self.stop.is_set():
                        self._push_imap_reads(client, folder)
                except Exception as exc:
                    failure = exc if isinstance(exc, SyncFailure) else SyncFailure('folder processing', exc)
                    errors.append(f'{folder} ({failure.stage}: {type(failure.cause).__name__})')
                    log_sync_failure(f'Folder {folder!r}', failure)
        self.status = {'sync_error': 'Could not sync: ' + ', '.join(errors)} if errors else {'synced_at': time.time()}
        IMAP_LOG.info('IMAP poll finished in %.2fs: folder_errors=%d', time.monotonic() - started, len(errors))

    def _push_imap_reads(self, client, folder):
        updates = sync_step('pending read-status lookup', self.store.pending_imap_reads, folder)
        if not updates:
            return
        client.use_uid = True
        selected = sync_step('writable folder selection', client.select_folder, folder, readonly=False)
        validity = selected.get(b'UIDVALIDITY')
        if type(validity) is not int or validity < 1:
            raise SyncFailure('read-status UIDVALIDITY check', ValueError('Invalid UIDVALIDITY'))
        stale = [update for update in updates if update[0] != validity]
        if stale:
            # UIDs can be reused after a UIDVALIDITY change. Never apply old writes to the new UIDs.
            sync_step('stale read-status cleanup', self.store.finish_imap_reads, folder, stale)
        for value, operation in ((True, client.add_flags), (False, client.remove_flags)):
            matching = [update for update in updates if update[0] == validity and update[2] == value]
            for start in range(0, len(matching), 100):
                batch = matching[start:start+100]
                sync_step('read-status update', operation, [uid for _, uid, _ in batch], [SEEN], silent=True)
                sync_step('read-status acknowledgement', self.store.finish_imap_reads, folder, batch)

    def _poll_folder(self, client, folder):
        selected = sync_step('read-only folder selection', client.select_folder, folder, readonly=True)
        try:
            count, validity = selected[b'EXISTS'], selected[b'UIDVALIDITY']
            if type(count) is not int or count < 0 or type(validity) is not int or validity < 1:
                raise ValueError('Invalid EXISTS or UIDVALIDITY')
        except (KeyError, ValueError) as exc:
            raise SyncFailure('folder metadata', exc) from exc
        IMAP_LOG.debug('Folder %r selected: messages=%d UIDVALIDITY=%d', folder, count, validity)
        if not count:
            IMAP_LOG.info('Folder %r is empty', folder)
            return
        # IMAPClient 4.3 converts every fetch ID to int when filtering results.
        # A range string reaches the server but then fails that conversion.
        client.use_uid = False
        first = max(1, count - self.settings.sync_limit + 1)
        try:
            entries = sync_step('UID window fetch', client.fetch, list(range(first, count + 1)), ['UID'])
        finally:
            client.use_uid = True
        uids = sorted(item[b'UID'] for item in entries.values() if b'UID' in item)[-self.settings.sync_limit:]
        missing = sync_step('local UID lookup', self.store.missing, folder, validity, uids)
        IMAP_LOG.info('Folder %r: window=%d new=%d known=%d', folder, len(uids), len(missing), len(uids) - len(missing))
        for start in range(0, len(missing), 10):
            if self.stop.is_set():
                return
            ids = missing[start:start+10]
            rows = sync_step('message body fetch', client.fetch, ids, ['INTERNALDATE', 'BODY.PEEK[]'])
            IMAP_LOG.debug('Folder %r fetched %d/%d rows (UID %d–%d)', folder, len(rows), len(ids), ids[0], ids[-1])
            for uid in ids:
                row = rows.get(uid, {})
                if row.get(b'BODY[]') is None or row.get(b'INTERNALDATE') is None:
                    IMAP_LOG.debug('Folder %r UID %d omitted: body or received date unavailable', folder, uid)
            try:
                batch = [(uid, row[b'BODY[]'], row[b'INTERNALDATE'].timestamp()) for uid, row in rows.items()
                         if row.get(b'BODY[]') is not None and row.get(b'INTERNALDATE') is not None]
            except (AttributeError, ValueError, OverflowError, OSError) as exc:
                raise SyncFailure('received timestamp conversion', exc) from exc
            sync_step('local message indexing', self.store.ingest, folder, validity, batch)
            IMAP_LOG.debug('Folder %r processed %d complete messages', folder, len(batch))

    def _ocr(self):
        while not self.stop.is_set():
            try:
                job = self.store.next_ocr()
                if not job:
                    self.stop.wait(1)
                    continue
                mid, ordinal = job
                started = time.monotonic()
                OCR_LOG.info('PDF extraction started: message id=%d attachment=%d', mid, ordinal)
                try:
                    _, attachments = parse(self.store.raw(mid))
                    text, failed = extract_pdf(attachments[ordinal].data, self.settings, self.stop)
                except (OSError, ValueError, LookupError, subprocess.SubprocessError) as exc:
                    OCR_LOG.debug('Could not read PDF attachment (%s)', type(exc).__name__)
                    text, failed = '', True
                if not self.stop.is_set():
                    self.store.finish_ocr(mid, ordinal, text, failed)
                    level = logging.WARNING if failed else logging.INFO
                    OCR_LOG.log(level, 'PDF extraction %s: message id=%d attachment=%d in %.2fs',
                                'incomplete' if failed else 'finished', mid, ordinal, time.monotonic() - started)
                else:
                    OCR_LOG.debug('PDF extraction stopped before indexing: message id=%d attachment=%d', mid, ordinal)
            except Exception as exc:
                OCR_LOG.warning('OCR worker failed (%s)', type(exc).__name__)
                self.stop.wait(2)


def extract_pdf(data, settings, stop):
    if len(data) > settings.ocr_mb * 1024 * 1024:
        OCR_LOG.debug('PDF skipped: attachment exceeds the configured %d MiB limit', settings.ocr_mb)
        return '', True
    env = {**os.environ, 'LC_ALL': 'C'}

    def poppler(*args):
        return subprocess.run(args, env=env, check=True, capture_output=True, timeout=30).stdout

    with tempfile.TemporaryDirectory(prefix='mail-ocr-') as directory:
        source = Path(directory) / 'source.pdf'
        source.write_bytes(data)
        try:
            info = poppler('pdfinfo', str(source)).decode(errors='replace')
        except (OSError, subprocess.SubprocessError) as exc:
            OCR_LOG.debug('PDF metadata read failed at pdfinfo (%s)', type(exc).__name__)
            return '', True
        count = re.search(r'^Pages:\s*(\d+)', info, re.MULTILINE)
        if not count or int(count.group(1)) < 1:
            OCR_LOG.debug('PDF metadata does not contain a valid page count')
            return '', True
        total = int(count.group(1))
        preview_count = min(total, settings.ocr_pages)
        OCR_LOG.debug('PDF has %d pages; extracting %d', total, preview_count)
        pages = []
        failed = total > settings.ocr_pages
        for n in range(1, preview_count + 1):
            if stop.is_set():
                break
            page = str(n)
            text = ''
            try:
                text = poppler('pdftotext', '-enc', 'UTF-8', '-f', page, '-l', page, str(source), '-').decode(errors='replace').strip()
            except (OSError, subprocess.SubprocessError) as exc:
                OCR_LOG.debug('PDF page %d: embedded text extraction failed at pdftotext (%s)', n, type(exc).__name__)
                failed = True
            if sum(c.isalnum() for c in text) < 15:
                OCR_LOG.debug('PDF page %d: rendering for OCR (%s)', n, settings.ocr_languages)
                prefix = str(Path(directory) / 'page')
                try:
                    poppler('pdftoppm', '-f', page, '-l', page, '-scale-to', '2500', '-singlefile', '-png', str(source), prefix)
                    if stop.is_set():
                        break
                    with Image.open(prefix + '.png') as image:
                        scanned = pytesseract.image_to_string(image, lang=settings.ocr_languages, timeout=30).strip()
                    if scanned and scanned != text:
                        text = '\n'.join(filter(None, (text, scanned)))
                except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
                    OCR_LOG.debug('PDF page %d: render or OCR failed (%s)', n, type(exc).__name__)
                    failed = True
                else:
                    OCR_LOG.debug('PDF page %d: OCR completed', n)
            else:
                OCR_LOG.debug('PDF page %d: using embedded text', n)
            pages.append(text)
        return '\n'.join(pages), failed


def _parsed_addresses(message, field):
    values = message.get_all(field, [])
    return [address for value in values for address in getattr(value, 'addresses', ())
            if address.username and address.domain]


def compose_defaults(store, sender, mid, mode):
    raw = store.raw(mid)
    original = BytesParser(policy=policy.default).parsebytes(raw)
    fields, _ = parse(raw)
    subject = fields['subject']
    quoted = '\n'.join('> ' + line for line in fields['body'].splitlines())
    if mode == 'forward':
        return {'to': '', 'cc': '', 'subject': subject if subject.lower().startswith('fwd:') else 'Fwd: ' + subject,
                'body': f"\n\n---------- Forwarded message ----------\nFrom: {fields['sender']}\n"
                        f"To: {fields['recipients']}\nSubject: {subject}\n\n{fields['body']}"}
    reply = _parsed_addresses(original, 'Reply-To') or _parsed_addresses(original, 'From')
    cc = []
    if mode == 'reply-all':
        identity = EmailMessage(policy=policy.default)
        identity['From'] = sender
        seen = {a.addr_spec.casefold() for a in [*reply, *_parsed_addresses(identity, 'From')]}
        for addr in _parsed_addresses(original, 'To') + _parsed_addresses(original, 'Cc'):
            key = addr.addr_spec.casefold()
            if key not in seen:
                seen.add(key)
                cc.append(str(addr))
    return {'to': ', '.join(map(str, reply)), 'cc': ', '.join(cc),
            'subject': subject if subject.lower().startswith('re:') else 'Re: ' + subject,
            'body': f"\n\n{fields['sender']} wrote:\n{quoted}"}


def smtp_send(settings, store, data, gmail=None):
    cfg = settings.smtp
    message = EmailMessage(policy=policy.SMTP)
    message['From'] = cfg['from_address']
    for field in ('to', 'cc', 'bcc', 'subject'):
        value = data.get(field, '')
        if not isinstance(value, str) or '\r' in value or '\n' in value:
            raise ValueError('Mail headers must be single-line strings')
        if value.strip():
            message[field] = value
    if not any(_parsed_addresses(message, field) for field in ('To', 'Cc', 'Bcc')) or any(
        getattr(message[field], 'defects', ()) for field in ('To', 'Cc', 'Bcc')
    ):
        raise ValueError('Enter valid recipient email addresses')
    message['Date'] = formatdate(localtime=True)
    message['Message-ID'] = make_msgid()
    body = data.get('body', '')
    if not isinstance(body, str):
        raise ValueError('Body must be plain text')
    message.set_content(body)
    mode = data.get('mode')
    forwarded = []
    if mode in ('reply', 'reply-all', 'forward'):
        mid = data.get('original')
        if type(mid) is not int:
            raise ValueError('Original message is required')
        raw = store.raw(mid)
        if mode == 'forward':
            _, forwarded = parse(raw)
        else:
            original = BytesParser(policy=policy.default).parsebytes(raw)
            original_id = original.get('Message-ID', '')
            if original_id:
                message['In-Reply-To'] = str(original_id)
                message['References'] = ' '.join(filter(None, (str(original.get('References', '')), str(original_id))))
    files = data.get('attachments', [])
    if not isinstance(files, list):
        raise ValueError('Invalid attachment list')
    total = 0

    def add(name, mime, raw):
        nonlocal total
        total += len(raw)
        if total > MAX_UPLOAD:
            raise ValueError('Attachments exceed the 24 MiB total limit')
        if not isinstance(name, str) or not name or '\r' in name or '\n' in name:
            raise ValueError('Invalid attachment name')
        if not isinstance(mime, str) or not re.fullmatch(r'[A-Za-z0-9.+-]+/[A-Za-z0-9.+-]+', mime):
            mime = 'application/octet-stream'
        maintype, subtype = mime.lower().split('/')
        if maintype in ('multipart', 'message'):
            # Forward opaque container attachments without constructing invalid nested MIME.
            maintype, subtype = 'application', 'octet-stream'
        message.add_attachment(raw, maintype=maintype, subtype=subtype, filename=name)

    for item in files:
        if not isinstance(item, dict) or not isinstance(item.get('data'), str):
            raise ValueError('Invalid attachment')
        add(item.get('name'), item.get('mime'), base64.b64decode(item['data'], validate=True))
    for attachment in forwarded:
        add(attachment.name, attachment.mime, attachment.data)
    access_token = None
    if cfg['auth'] == 'gmail_oauth2':
        gmail = gmail or GmailAccessToken(settings.imap['oauth'])
        access_token = gmail.get()
    # SMTP.send_message strips Bcc on the wire. The local copy retains it.
    context = mail_tls_context(cfg)
    if cfg['tls'] == 'ssl':
        client = smtplib.SMTP_SSL(cfg['host'], cfg['port'], timeout=30, context=context)
    else:
        client = smtplib.SMTP(cfg['host'], cfg['port'], timeout=30)
    try:
        if cfg['tls'] == 'starttls':
            client.starttls(context=context)
        if access_token is None:
            client.login(cfg['username'], cfg['password'])
        else:
            client.ehlo_or_helo_if_needed()
            # smtplib base64-encodes the response. Google expects an empty reply to an error challenge.
            initial = f"user={cfg['username']}\x01auth=Bearer {access_token}\x01\x01"
            try:
                client.auth('XOAUTH2', lambda challenge=None: initial if challenge is None else '')
            except smtplib.SMTPAuthenticationError:
                gmail.invalidate(access_token)
                raise GmailTokenError('Gmail rejected SMTP authorization. Check the connected account and try again.') from None
        rejected = client.send_message(message)
    finally:
        # Closing the connection must not turn an accepted send into a reported failure.
        try:
            client.close()
        except OSError:
            pass
    try:
        store.add_sent(message.as_bytes())
    except Exception as exc:
        LOG.error('SMTP accepted a message, but the local Sent write failed (%s)', type(exc).__name__)
        return {'sent': True, 'warning': 'Sent, but the local Sent copy could not be saved.'}
    return {'sent': True, 'warning': 'Sent, but one or more recipients were rejected.' if rejected else ''}

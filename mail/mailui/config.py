import os
import re
import tempfile
import threading
from ipaddress import ip_address
from pathlib import Path

import yaml

from .authentication import AUTH_SERVICE_ID
from .gmail import valid_proxy_url, valid_token


SORT_DEFAULTS = {'date': 'desc', 'star': 'desc', 'subject': 'asc', 'from': 'asc'}
SIDEBAR_SECTIONS = {'folders', 'labels', 'search_folders'}


class Settings:
    def __init__(self, path):
        self.path = Path(path).expanduser().resolve()
        self.lock = threading.RLock()
        self.data = yaml.safe_load(self.path.read_text())
        if not isinstance(self.data, dict):
            raise ValueError('Configuration must be a YAML mapping')
        data = self.data
        self.imap = self._account('imap', 'ssl', 993)
        self.smtp = self._account('smtp', 'starttls', 587)
        server = self._mapping(data.get('server', {}), 'server')
        self.server_host = self._server_host(server.get('host', '127.0.0.1'))
        self.server_port = self._int(server, 'port', 8765, 1)
        if self.server_port > 65535:
            raise ValueError('server.port must be ≤ 65535')
        self.folders = self._strings(self.imap.get('folders', ['INBOX']), 'imap.folders')
        ids = self._strings(self.imap.get('trusted_authserv_ids', []), 'imap.trusted_authserv_ids')
        if any(not AUTH_SERVICE_ID.fullmatch(service) for service in ids):
            raise ValueError('imap.trusted_authserv_ids must contain exact Authentication-Results service IDs')
        self.trusted_authserv_ids = frozenset(service.lower().rstrip('.') for service in ids)
        labels = data.get('labels', [])
        if isinstance(labels, dict):
            self.labels = self._strings(list(labels), 'labels')
            if any(not isinstance(color, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', color) for color in labels.values()):
                raise ValueError('Label colors must be quoted hex strings, e.g. "#DB2777"')
            self.label_colors = dict(labels)
        else:
            self.labels = self._strings(labels, 'labels')
            self.label_colors = {}
        self.poll = self._int(self.imap, 'poll_seconds', 60, 1)
        self.sync_limit = self._int(self.imap, 'sync_limit', 100, 1)
        self.update_read_status = self.imap.get('update_read_status', False)
        if type(self.update_read_status) is not bool:
            raise ValueError('imap.update_read_status must be a YAML boolean')
        self.imap_log_level = self._log_level(self.imap.get('log_level', 'WARNING'), 'imap.log_level')
        log = self._mapping(data.get('logging', {}), 'logging')
        self.log_level = self._log_level(log.get('level', 'INFO'), 'logging.level')
        retention = self._mapping(data.get('retention', {}), 'retention')
        self.folder_limit = self._int(retention, 'per_folder', 100, 0)
        self.global_limit = self._int(retention, 'received_total', 1000, 0)
        self.sent_limit = self._int(retention, 'sent', 100, 0)
        self.trash_days = self._int(retention, 'trash_days', 7, 1)
        ocr = self._mapping(data.get('ocr', {}), 'ocr')
        langs = self._strings(ocr.get('languages', ['rus', 'eng']), 'ocr.languages')
        if not langs or any(not lang.isascii() or not lang.isalnum() for lang in langs):
            raise ValueError('ocr.languages must contain valid Tesseract language codes')
        self.ocr_languages = '+'.join(langs)
        self.ocr_pages = self._int(ocr, 'max_pages', 100, 1)
        self.ocr_mb = self._int(ocr, 'max_pdf_mb', 25, 1)
        self._validate_searches(data.get('search_folders', {}))
        self._ui_preferences(data.get('ui', {}))
        db = data.get('database', 'mail-data/mail.sqlite3')
        if not isinstance(db, str) or not db.strip():
            raise ValueError('database must be a file path')
        self.database = self.path.parent / Path(db).expanduser()

    @staticmethod
    def _server_host(value):
        if isinstance(value, str):
            if value == 'localhost':
                return '127.0.0.1'
            try:
                address = ip_address(value)
                if address.is_loopback and '%' not in value:
                    return str(address)
            except ValueError:
                pass
        raise ValueError('server.host must be a loopback IP address or localhost; Mailbox has no network login')

    @staticmethod
    def _log_level(level, name):
        if not isinstance(level, str) or level.upper() not in ('DEBUG', 'INFO', 'WARNING', 'ERROR'):
            raise ValueError(f'{name} must be DEBUG, INFO, WARNING, or ERROR')
        return level.upper()

    @staticmethod
    def _mapping(value, name):
        if not isinstance(value, dict):
            raise ValueError(f'{name} must be a mapping')
        return value

    @staticmethod
    def _strings(value, name):
        if not isinstance(value, list) or any(not isinstance(x, str) or not x.strip() for x in value):
            raise ValueError(f'{name} must be a list of non-empty strings')
        return list(dict.fromkeys(value))

    @staticmethod
    def _int(mapping, key, default, minimum):
        value = mapping.get(key, default)
        if type(value) is not int or value < minimum:
            raise ValueError(f'{key} must be an integer ≥ {minimum}')
        return value

    def _account(self, key, tls, port):
        account = dict(self._mapping(self.data.get(key), key))
        auth = account.get('auth', 'password')
        if auth not in ('password', 'gmail_oauth2') and not (key == 'imap' and auth == 'gmail_access_token'):
            allowed = 'password, gmail_oauth2, or gmail_access_token' if key == 'imap' else 'password or gmail_oauth2'
            raise ValueError(f'{key}.auth must be {allowed}')
        account['auth'] = auth
        if key == 'smtp' and auth == 'gmail_oauth2':
            if self.imap['auth'] != 'gmail_oauth2':
                raise ValueError('smtp.auth: gmail_oauth2 requires imap.auth: gmail_oauth2')
            account.setdefault('host', 'smtp.gmail.com')
            account.setdefault('username', self.imap['username'])
            port = 465 if account.get('tls') == 'ssl' else 587
        fields = ('host', 'username', 'password') if auth == 'password' else ('host', 'username')
        for field in fields:
            if not isinstance(account.get(field), str) or not account[field].strip():
                raise ValueError(f'{key}.{field} is required')
        account['tls'] = account.get('tls', tls)
        if account['tls'] not in ('ssl', 'starttls'):
            raise ValueError(f'{key}.tls must be ssl or starttls')
        account['ignore_ssl_errors'] = account.get('ignore_ssl_errors', False)
        if type(account['ignore_ssl_errors']) is not bool:
            raise ValueError(f'{key}.ignore_ssl_errors must be a YAML boolean')
        account['port'] = self._int(account, 'port', port, 1)
        if account['port'] > 65535:
            raise ValueError(f'{key}.port must be ≤ 65535')
        if key == 'imap' and auth in ('gmail_oauth2', 'gmail_access_token'):
            if (account['host'].lower() != 'imap.gmail.com' or account['port'] != 993
                    or account['tls'] != 'ssl' or account['ignore_ssl_errors']):
                raise ValueError('Gmail OAuth2 requires imap.gmail.com:993 with tls: ssl and certificate verification enabled')
            if not valid_token(account['username']):
                raise ValueError('Gmail IMAP username must not contain whitespace or control characters')
            oauth = self._mapping(account.get('oauth'), 'imap.oauth')
            if auth == 'gmail_access_token':
                token = oauth.get('access_token')
                if not isinstance(token, str) or not token or not token.isascii() or not token.isprintable() or any(c.isspace() for c in token):
                    raise ValueError('imap.oauth.access_token must be a non-empty access token without whitespace')
            else:
                for field in ('client_id', 'client_secret'):
                    if not valid_token(oauth.get(field)):
                        raise ValueError(f'imap.oauth.{field} is required and must not contain whitespace')
                if oauth.get('refresh_token') not in (None, '') and not valid_token(oauth['refresh_token']):
                    raise ValueError('imap.oauth.refresh_token must be a token without whitespace')
                if oauth.get('proxy') is not None and not valid_proxy_url(oauth['proxy']):
                    raise ValueError('imap.oauth.proxy must be an HTTP proxy URL such as http://127.0.0.1:8080')
        if key == 'smtp':
            if auth == 'gmail_oauth2':
                if account['host'].lower() != 'smtp.gmail.com' or account['port'] != port or account['ignore_ssl_errors']:
                    raise ValueError('Gmail SMTP OAuth2 requires verified TLS at smtp.gmail.com:587 (starttls) or :465 (ssl)')
                if account['username'].casefold() != self.imap['username'].casefold():
                    raise ValueError('Gmail SMTP OAuth2 requires the same username as Gmail IMAP')
                account['username'] = self.imap['username']
            account.setdefault('from_address', account['username'])
            if not isinstance(account['from_address'], str) or not account['from_address'].strip():
                raise ValueError('smtp.from_address must be a non-empty string')
        return account

    @staticmethod
    def _validate_searches(searches):
        if not isinstance(searches, dict) or any(
            not isinstance(k, str) or not 0 < len(k.strip()) <= 100
            or not isinstance(v, str) or not 0 < len(v.strip()) <= 2000
            for k, v in searches.items()
        ):
            raise ValueError('search_folders must map names to non-empty queries')

    def searches(self):
        with self.lock:
            return dict(self.data.get('search_folders', {}))

    @classmethod
    def _ui_preferences(cls, value):
        ui = cls._mapping(value, 'ui')
        width = cls._int(ui, 'mail_list_percent', 54, 25)
        if width > 75:
            raise ValueError('ui.mail_list_percent must be between 25 and 75')
        height = cls._int(ui, 'mail_list_height_percent', 45, 25)
        if height > 75:
            raise ValueError('ui.mail_list_height_percent must be between 25 and 75')
        layout = ui.get('mail_layout', 'side_by_side')
        if layout not in ('side_by_side', 'stacked'):
            raise ValueError('ui.mail_layout must be side_by_side or stacked')
        compact = ui.get('compact_list', False)
        if type(compact) is not bool:
            raise ValueError('ui.compact_list must be a YAML boolean')
        threads = ui.get('threaded', False)
        if type(threads) is not bool:
            raise ValueError('ui.threaded must be a YAML boolean')
        column = ui.get('sort_column', 'date')
        if not isinstance(column, str) or column not in SORT_DEFAULTS:
            raise ValueError('ui.sort_column must be star, subject, from, or date')
        default_order = ui.get('date_order', SORT_DEFAULTS[column]) if column == 'date' else SORT_DEFAULTS[column]
        order = ui.get('sort_order', default_order)
        if order not in ('asc', 'desc'):
            raise ValueError('ui.sort_order must be asc or desc')
        sections = cls._strings(ui.get('collapsed_sections', []), 'ui.collapsed_sections')
        if set(sections) - SIDEBAR_SECTIONS:
            raise ValueError('ui.collapsed_sections can contain only folders, labels, and search_folders')
        return {'mail_list_percent': width, 'mail_list_height_percent': height, 'mail_layout': layout,
                'compact_list': compact, 'threaded': threads, 'sort_column': column, 'sort_order': order,
                'collapsed_sections': sections}

    def ui_preferences(self):
        with self.lock:
            return self._ui_preferences(self.data.get('ui', {}))

    def save_ui(self, changes):
        if (not isinstance(changes, dict) or not changes
                or set(changes) - {'mail_list_percent', 'mail_list_height_percent', 'mail_layout', 'compact_list',
                                   'threaded', 'sort_column', 'sort_order', 'collapsed_sections'}):
            raise ValueError('Invalid UI settings')
        with self.lock:
            updated = self._mapping(yaml.safe_load(self.path.read_text()), 'configuration')
            ui = {**self._mapping(updated.get('ui', {}), 'ui'), **changes}
            preferences = self._ui_preferences(ui)
            updated['ui'] = ui
            self._write(updated)
            self.data['ui'] = ui
            return preferences

    def save_gmail_refresh_token(self, refresh_token):
        if not valid_token(refresh_token):
            raise ValueError('Invalid Gmail refresh token')
        with self.lock:
            try:
                updated = self._mapping(yaml.safe_load(self.path.read_text()), 'configuration')
            except yaml.YAMLError:
                raise ValueError('Invalid YAML configuration') from None
            imap = self._mapping(updated.get('imap'), 'imap')
            oauth = self._mapping(imap.get('oauth'), 'imap.oauth')
            if self.imap['auth'] != 'gmail_oauth2' or imap != self.data['imap']:
                raise ValueError('IMAP configuration changed; restart Mailbox')
            credentials = {**oauth, 'refresh_token': refresh_token}
            imap['oauth'] = credentials
            self._write(updated)
            self.imap['oauth'] = credentials
            self.data['imap'] = imap

    def save_search(self, name, query, original_name=None):
        with self.lock:
            # Read again to retain unrelated YAML changes made while the app is open.
            updated = self._mapping(yaml.safe_load(self.path.read_text()), 'configuration')
            searches = dict(self._mapping(updated.get('search_folders', {}), 'search_folders'))
            if original_name is not None:
                if query is None or not isinstance(original_name, str):
                    raise ValueError('Editing a search folder requires its original name and a query')
                if original_name not in searches:
                    raise LookupError('This search folder no longer exists')
                if name != original_name and name in searches:
                    raise ValueError('A search folder with that name already exists')
                searches = {name if key == original_name else key: query if key == original_name else value
                            for key, value in searches.items()}
            elif query is None:
                searches.pop(name, None)
            else:
                if name in searches:
                    raise ValueError('A search folder with that name already exists')
                searches[name] = query
            self._validate_searches(searches)
            updated['search_folders'] = searches
            self._write(updated)
            self.data['search_folders'] = searches

    def _write(self, updated):
        fd, temporary = tempfile.mkstemp(dir=self.path.parent, prefix='.mail-config-')
        try:
            with os.fdopen(fd, 'w') as stream:
                yaml.safe_dump(updated, stream, sort_keys=False, allow_unicode=True)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        finally:
            Path(temporary).unlink(missing_ok=True)

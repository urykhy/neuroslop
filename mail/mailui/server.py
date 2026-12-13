import hmac
import json
import logging
import secrets
from pathlib import Path
from threading import Lock, Thread

import cherrypy
from cherrypy.lib.static import serve_file

from .attachments import read_attachment
from .authentication import summarize_authentication
from .config import SORT_DEFAULTS
from .gmail import GmailAuthorization, GmailTokenError
from .message import header_text
from .previews import PreviewError, preview_kind, render_preview
from .services import compose_defaults, smtp_send


LOG = logging.getLogger(__name__)
ACTION_LOG = logging.getLogger('mailui.actions')
PAGE_SIZE = 100
CSP = "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' blob:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"


def server_authority():
    host, port = cherrypy.server.bound_addr
    return f'[{host}]:{port}' if ':' in host else f'{host}:{port}'


def secure():
    authority = server_authority()
    if cherrypy.request.headers.get('Host') != authority:
        raise cherrypy.HTTPError(403)
    origin = cherrypy.request.headers.get('Origin')
    if origin and origin != f'http://{authority}':
        raise cherrypy.HTTPError(403)
    headers = cherrypy.response.headers
    headers['Content-Security-Policy'] = CSP
    headers['X-Content-Type-Options'] = 'nosniff'
    headers['X-Frame-Options'] = 'DENY'
    headers['Referrer-Policy'] = 'no-referrer'
    headers['Cache-Control'] = 'no-store'


cherrypy.tools.mail_security = cherrypy.Tool('before_handler', secure, priority=20)


def launch_browser(url):
    import webbrowser

    try:
        webbrowser.open(url)
    except (OSError, webbrowser.Error):
        # The local UI also shows the URL if launching the browser fails.
        pass


class API:
    def __init__(self, settings, store, workers, token, desktop=False):
        self.settings = settings
        self.store = store
        self.workers = workers
        self.token = token
        self.desktop = desktop
        self.native_save = None
        self.save_dialog_lock = Lock()
        self.gmail = (GmailAuthorization(settings, workers.sync_soon)
                      if settings.imap['auth'] == 'gmail_oauth2' else None)

    def _require_token(self):
        provided = cherrypy.request.headers.get('X-Mail-Token', '')
        if not hmac.compare_digest(self.token.encode(), provided.encode()):
            raise cherrypy.HTTPError(403)

    @cherrypy.expose
    @cherrypy.tools.json_out()
    def data(self, view='all', name='', q='', offset='0', id=None, mode=None, order=None, sort=None, threads=None):
        self._require_token()
        if cherrypy.request.method != 'GET':
            raise cherrypy.HTTPError(405)
        try:
            if id is not None:
                mid = int(id)
                if mode == 'authentication':
                    return summarize_authentication(self.store.raw(mid), self.settings.trusted_authserv_ids)
                if mode == 'headers':
                    headers = header_text(self.store.raw(mid))
                    ACTION_LOG.debug('Opened message headers: id=%d', mid)
                    return {'headers': headers}
                if mode == 'thread':
                    return {'messages': self.store.thread_members(mid)}
                if mode is not None:
                    if mode not in ('reply', 'reply-all', 'forward'):
                        raise ValueError('Unknown compose action')
                    draft = compose_defaults(self.store, self.settings.smtp['from_address'], mid, mode)
                    ACTION_LOG.debug('Prepared %s for message id=%d', mode, mid)
                    return draft
                detail = self.store.detail(mid)
                for attachment in detail['attachments']:
                    attachment['preview'] = preview_kind(attachment['name'], attachment['mime'])
                return detail
            start = int(offset)
            if start < 0:
                raise ValueError('Invalid page offset')
            searches = self.settings.searches()
            if view == 'search':
                if name not in searches:
                    raise LookupError('This search folder no longer exists')
                q = searches[name]
            ui = self.settings.ui_preferences()
            if threads is not None and threads not in ('0', '1'):
                raise ValueError('threads must be 0 or 1')
            threaded = ui['threaded'] if threads is None else threads == '1'
            column = ui['sort_column'] if sort is None else sort
            if not isinstance(column, str) or column not in SORT_DEFAULTS:
                raise ValueError('Sort column must be star, subject, from, or date')
            if order is None:
                order = ui['sort_order'] if column == ui['sort_column'] else SORT_DEFAULTS.get(column, 'desc')
            records, total = self.store.page(view=view, name=name, query=q, limit=PAGE_SIZE, offset=start,
                                             order=order, sort_by=column, threaded=threaded)
            unread = self.store.sidebar_counts()
            return {'messages': records, 'total_messages': total, 'page_size': PAGE_SIZE,
                    'has_more': start + PAGE_SIZE < total, 'folders': list(unread['folders']), 'unread': unread,
                    'labels': self.settings.labels, 'label_colors': self.settings.label_colors,
                    'searches': searches, 'ui': ui, 'gmail': self.gmail.status() if self.gmail else None,
                    **self.workers.sync_status()}
        except LookupError as exc:
            cherrypy.response.status = 404
            return {'error': str(exc)}
        except ValueError as exc:
            cherrypy.response.status = 400
            return {'error': str(exc)}

    @cherrypy.expose
    @cherrypy.tools.json_out()
    def storage_stats(self):
        self._require_token()
        if cherrypy.request.method != 'GET':
            raise cherrypy.HTTPError(405)
        return self.store.storage_stats()

    @cherrypy.expose
    @cherrypy.tools.json_in()
    @cherrypy.tools.json_out()
    def change(self):
        self._require_token()
        if cherrypy.request.method != 'POST':
            raise cherrypy.HTTPError(405)
        data = cherrypy.request.json
        if not isinstance(data, dict):
            raise cherrypy.HTTPError(400)
        action = data.get('action')
        try:
            if action == 'sync-now':
                self.workers.sync_soon()
                cherrypy.response.status = 202
                return {'queued': True}
            if action == 'connect-gmail':
                if not self.gmail:
                    raise cherrypy.HTTPError(404)
                try:
                    authorization_url = self.gmail.begin(f'http://{server_authority()}/gmail_callback')
                except GmailTokenError as exc:
                    cherrypy.response.status = 409
                    return {'error': str(exc)}
                if self.desktop:
                    Thread(target=launch_browser, args=(authorization_url,), daemon=True).start()
                return {'gmail': self.gmail.status(), 'authorization_url': authorization_url}
            if action == 'save-attachment':
                if self.native_save is None:
                    raise cherrypy.HTTPError(404)
                if not self.save_dialog_lock.acquire(blocking=False):
                    cherrypy.response.status = 409
                    return {'error': 'An attachment Save As dialog is already open.'}
                try:
                    result = self.native_save(data.get('id'), data.get('ordinal'))
                    if 'error' in result:
                        cherrypy.response.status = 400
                    elif result.get('saved'):
                        ACTION_LOG.info('Saved attachment: message id=%d attachment=%d', data['id'], data['ordinal'])
                    else:
                        ACTION_LOG.debug('Attachment save cancelled')
                    return result
                finally:
                    self.save_dialog_lock.release()
            if action == 'save-ui':
                return {'ui': self.settings.save_ui(data.get('preferences'))}
            if action == 'save-search':
                name, query = data.get('name'), data.get('query')
                if not isinstance(name, str) or not 0 < len(name.strip()) <= 100:
                    raise ValueError('Enter a search folder name (up to 100 characters)')
                if 'query' not in data:
                    raise ValueError('A search query is required')
                original = data.get('original_name')
                self.settings.save_search(name if query is None else name.strip(), query, original)
                operation = 'deleted' if query is None else 'updated' if original is not None else 'created'
                ACTION_LOG.info('Saved search %s', operation)
                return {'searches': self.settings.searches()}
            if action == 'send':
                mode = data.get('mode')
                mode = mode if mode in ('reply', 'reply-all', 'forward') else 'compose'
                ACTION_LOG.info('SMTP send requested: mode=%s', mode)
                try:
                    if self.settings.smtp['auth'] == 'gmail_oauth2':
                        result = smtp_send(self.settings, self.store, data, self.workers.gmail_credentials())
                    else:
                        result = smtp_send(self.settings, self.store, data)
                    ACTION_LOG.info('SMTP accepted message: mode=%s warning=%s', mode, bool(result.get('warning')))
                    return result
                except GmailTokenError as exc:
                    LOG.warning('Gmail SMTP authorization failed')
                    cherrypy.response.status = 502
                    return {'error': str(exc)}
                except (OSError, UnicodeError) as exc:
                    LOG.warning('SMTP failed (%s)', type(exc).__name__)
                    cherrypy.response.status = 502
                    return {'error': 'SMTP did not confirm delivery. Check the configuration and the recipient before retrying.'}
            mid = data.get('id')
            if type(mid) is not int:
                raise ValueError('Message ID is required')
            result = self.store.change(mid, data)
            if action == 'read' and self.settings.update_read_status:
                self.workers.sync_soon()
            if action in ('star', 'read'):
                ACTION_LOG.info('Message action=%s id=%d value=%s', action, mid, data['value'])
            elif action == 'labels':
                ACTION_LOG.info('Message action=labels id=%d selected_count=%d', mid, len(set(data['value'])))
            elif action == 'restore':
                ACTION_LOG.info('Message restored: id=%d auto_starred=%s', mid, result.get('auto_starred', False))
            elif action == 'delete':
                ACTION_LOG.info('Message moved to Trash: id=%d', mid)
            return result
        except LookupError as exc:
            cherrypy.response.status = 404
            return {'error': str(exc)}
        except ValueError as exc:
            cherrypy.response.status = 400
            return {'error': str(exc)}
        except OSError:
            cherrypy.response.status = 500
            return {'error': 'Could not write the configuration or local storage'}

    @cherrypy.expose
    def preview(self, id, ordinal, page='1'):
        self._require_token()
        if cherrypy.request.method != 'GET':
            raise cherrypy.HTTPError(405)
        try:
            attachment = read_attachment(self.store, int(id), int(ordinal))
            page_number = int(page)
            if page_number < 1:
                raise ValueError
        except (ValueError, LookupError):
            raise cherrypy.HTTPError(404) from None
        try:
            content, mime, pages = render_preview(attachment, self.settings, page_number)
        except PreviewError as exc:
            cherrypy.response.status = 422
            cherrypy.response.headers['Content-Type'] = 'application/json'
            return json.dumps({'error': str(exc)}).encode()
        ACTION_LOG.debug('Preview rendered: message id=%d attachment=%d page=%d', int(id), int(ordinal), page_number)
        cherrypy.response.headers['Content-Type'] = mime
        if pages:
            cherrypy.response.headers['X-Preview-Pages'] = str(pages[0])
            cherrypy.response.headers['X-PDF-Pages'] = str(pages[1])
        return content

    @cherrypy.expose
    def attachment(self, id, ordinal):
        self._require_token()
        if cherrypy.request.method != 'GET':
            raise cherrypy.HTTPError(405)
        try:
            attachment = read_attachment(self.store, int(id), int(ordinal))
        except (ValueError, LookupError):
            raise cherrypy.HTTPError(404) from None
        ACTION_LOG.debug('Served attachment download: message id=%d attachment=%d', int(id), int(ordinal))
        cherrypy.response.headers['Content-Type'] = 'application/octet-stream'
        cherrypy.response.headers['Content-Disposition'] = 'attachment'
        return attachment.data


class Root:
    def __init__(self, settings, store, workers, frontend, desktop=False):
        self.frontend = Path(frontend).resolve()
        self.token = secrets.token_hex(32)
        self.api = API(settings, store, workers, self.token, desktop=desktop)
        page = (self.frontend / 'index.html').read_text()
        meta = f'<meta name="mail-token" content="{self.token}">'
        if desktop:
            meta += '<meta name="mail-desktop" content="true">'
        self.page = page.replace('</head>', meta + '</head>').encode()

    @cherrypy.expose
    def index(self):
        cherrypy.response.headers['Content-Type'] = 'text/html; charset=utf-8'
        return self.page

    @cherrypy.expose
    def gmail_callback(self, state=None, code=None, error=None, **_ignored):
        if not self.api.gmail:
            raise cherrypy.HTTPError(404)
        if cherrypy.request.method != 'GET':
            raise cherrypy.HTTPError(405)
        connected = self.api.gmail.finish(state, code, error)
        # Do not echo OAuth parameters or leave them in the final browser page URL.
        raise cherrypy.HTTPRedirect('/gmail_result?connected=' + ('1' if connected else '0'), 303)

    @cherrypy.expose
    def gmail_result(self, connected='0'):
        cherrypy.response.headers['Content-Type'] = 'text/plain; charset=utf-8'
        result = 'Gmail connected.' if connected == '1' else 'Gmail sign-in did not complete.'
        return f'{result} You can close this tab and return to Mailbox.'

    @cherrypy.expose
    def assets(self, name):
        asset = self.frontend / 'assets' / name
        if asset.parent != self.frontend / 'assets' or name in ('.', '..') or not asset.is_file():
            raise cherrypy.HTTPError(404)
        return serve_file(str(asset))


def start_server(root, *, host='127.0.0.1', port=0):
    cherrypy.config.update({'server.socket_host': host, 'server.socket_port': port,
                            'server.max_request_body_size': 36 * 1024 * 1024, 'log.screen': False,
                            'engine.autoreload.on': False, 'request.show_tracebacks': False, 'log.access_file': ''})
    # OAuth callbacks carry a one-time authorization code in the request URL.
    cherrypy.log.access_log.propagate = False
    app = cherrypy.tree.mount(root, '/', {'/': {'tools.mail_security.on': True}})
    app.log.access_log.propagate = False
    cherrypy.engine.start()
    return f'http://{server_authority()}/'

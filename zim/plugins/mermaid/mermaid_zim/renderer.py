"""Render Mermaid in an isolated WebKitGTK view, with no network or CLI."""

import base64
from hashlib import sha256
import json
import mimetypes
from pathlib import Path
from urllib.parse import unquote, urlsplit

import gi

gi.require_version('WebKit2', '4.1')
from gi.repository import Gio, GLib, Gtk, WebKit2


WEB_ROOT = Path(__file__).with_name('web').resolve()
SCHEME = 'zim-mermaid'
ENTRY = f'{SCHEME}://renderer/index.html'


def bundle_id():
    # Vite's entry changes with JS, dependencies, and renderer settings.
    return sha256((WEB_ROOT / 'index.html').read_bytes()).digest()


def serve_asset(request):
    try:
        uri = urlsplit(request.get_uri())
        path = (WEB_ROOT / unquote(uri.path).lstrip('/')).resolve()
        if uri.netloc != 'renderer' or not path.is_relative_to(WEB_ROOT):
            raise FileNotFoundError(uri.path)
        data = path.read_bytes()
    except (OSError, ValueError):
        request.finish_error(GLib.Error.new_literal(
            Gio.io_error_quark(), 'Mermaid asset not found', Gio.IOErrorEnum.NOT_FOUND))
        return
    mime = 'text/javascript' if path.suffix == '.js' else mimetypes.guess_type(path)[0]
    request.finish(Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(data)),
                   len(data), mime or 'application/octet-stream')


class Renderer:
    def __init__(self, on_ready, on_unavailable):
        self.on_ready = on_ready
        self.on_unavailable = on_unavailable
        self.ready = False
        self.started = False
        self.sequence = 0
        self.callback = None
        self.timer = None
        self.closed = False

        self.manager = WebKit2.UserContentManager()
        self.message_handler = self.manager.connect('script-message-received::mermaid', self._message)
        self.manager.register_script_message_handler('mermaid')
        self.context = WebKit2.WebContext.new_ephemeral()
        self.context.register_uri_scheme(SCHEME, serve_asset)
        security = self.context.get_security_manager()
        security.register_uri_scheme_as_secure(SCHEME)
        security.register_uri_scheme_as_cors_enabled(SCHEME)
        self.web = WebKit2.WebView(web_context=self.context, user_content_manager=self.manager)
        self.web_handlers = (
            self.web.connect('decide-policy', self._policy),
            self.web.connect('load-failed', self._load_failed),
            self.web.connect('web-process-terminated', self._terminated),
        )
        self.window = Gtk.OffscreenWindow(default_width=800, default_height=600)
        self.window.add(self.web)

    def start(self):
        self.timer = GLib.timeout_add_seconds(20, self._timed_out)
        self.window.show_all()
        self.web.load_uri(ENTRY)

    def render(self, source, callback):
        assert self.ready and self.callback is None
        self.sequence += 1
        self.callback = callback
        self.timer = GLib.timeout_add_seconds(20, self._timed_out)
        script = f'window.renderDiagram({self.sequence}, {json.dumps(source)}); void 0'
        self.web.evaluate_javascript(script, -1, None, ENTRY, None, self._evaluated, None)

    def _policy(self, _view, decision, kind):
        if kind == WebKit2.PolicyDecisionType.RESPONSE:
            return False
        if kind == WebKit2.PolicyDecisionType.NAVIGATION_ACTION and not self.started:
            if decision.get_navigation_action().get_request().get_uri() == ENTRY:
                self.started = True
                return False
        decision.ignore()
        return True

    def _load_failed(self, _web, _event, _uri, error):
        self._unavailable(f'Could not load Mermaid: {error.message}')
        return True

    def _terminated(self, _web, _reason):
        self._unavailable('The Mermaid renderer stopped. Reopen the editor to try again.')

    def _evaluated(self, web, result, _data):
        try:
            web.evaluate_javascript_finish(result)
        except GLib.Error as error:
            if not self.closed:
                self._unavailable(error.message)

    def _message(self, _manager, result):
        message = json.loads(result.get_js_value().to_string())
        if message['kind'] == 'ready' and not self.ready and self.timer is not None:
            self._stop_timer()
            self.ready = True
            self.on_ready()
        elif self.callback is not None and message.get('id') == self.sequence:
            self._stop_timer()
            callback, self.callback = self.callback, None
            if message['kind'] == 'rendered':
                prefix = 'data:image/png;base64,'
                try:
                    encoded = message['png']
                    if not encoded.startswith(prefix):
                        raise ValueError('Missing PNG data')
                    png = base64.b64decode(encoded[len(prefix):], validate=True)
                except ValueError:
                    callback(None, 'Mermaid did not return a PNG preview.')
                else:
                    callback(png, None)
            else:
                callback(None, message['error'])

    def _timed_out(self):
        self.timer = None
        self._unavailable('Mermaid did not respond. Reopen the editor to try again.')
        return GLib.SOURCE_REMOVE

    def _unavailable(self, message):
        self._stop_timer()
        self.ready = False
        self.callback = None
        self.on_unavailable(message)

    def _stop_timer(self):
        if self.timer is not None:
            GLib.source_remove(self.timer)
            self.timer = None

    def close(self):
        self.closed = True
        self.callback = None
        self._stop_timer()
        self.manager.disconnect(self.message_handler)
        self.manager.unregister_script_message_handler('mermaid')
        for handler in self.web_handlers:
            self.web.disconnect(handler)
        self.web.stop_loading()
        self.window.destroy()

"""A GTK editor window hosting only the locally bundled web app."""

import json
import logging
import mimetypes
from pathlib import Path
from urllib.parse import unquote, urlsplit

import gi

gi.require_version('WebKit2', '4.1')
from gi.repository import Gio, GLib, Gtk, WebKit2

from .editor_size import size_editor


WEB_ROOT = Path(__file__).with_name('web').resolve()
SCHEME = 'zim-excalidraw'
ENTRY = f'{SCHEME}://editor/index.html'
LOG = logging.getLogger(__name__)


def serve_asset(request):
    try:
        uri = urlsplit(request.get_uri())
        path = (WEB_ROOT / unquote(uri.path).lstrip('/')).resolve()
        if uri.netloc != 'editor' or not path.is_relative_to(WEB_ROOT):
            raise FileNotFoundError(uri.path)
        data = path.read_bytes()
    except (OSError, ValueError):
        request.finish_error(GLib.Error.new_literal(
            Gio.io_error_quark(), 'Editor asset not found', Gio.IOErrorEnum.NOT_FOUND))
        return
    mime = {'.js': 'text/javascript', '.woff2': 'font/woff2'}.get(path.suffix)
    request.finish(Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(data)),
                   len(data), mime or mimetypes.guess_type(path)[0] or 'application/octet-stream')


class Editor(Gtk.Dialog):
    def __init__(self, parent, scene, on_save, *, insert=False):
        title = 'New Excalidraw Drawing' if insert else 'Edit Excalidraw Drawing'
        super().__init__(title=title, transient_for=parent.get_toplevel(), modal=True,
                         destroy_with_parent=True)
        size_editor(self, 1100, 750)
        self.scene = scene
        self.on_save = on_save
        self.insert = insert
        self.ready = False
        self.pending = None
        self.started = False
        self.startup_timeout = None
        self.connect('delete-event', self._delete)

        self.manager = WebKit2.UserContentManager()
        self.message_handler = self.manager.connect('script-message-received::editor', self._message)
        self.manager.register_script_message_handler('editor')
        self.context = WebKit2.WebContext.new_ephemeral()
        self.context.register_uri_scheme(SCHEME, serve_asset)
        security = self.context.get_security_manager()
        security.register_uri_scheme_as_secure(SCHEME)
        security.register_uri_scheme_as_cors_enabled(SCHEME)
        self.web = WebKit2.WebView(web_context=self.context, user_content_manager=self.manager)
        self.web_handlers = (
            self.web.connect('decide-policy', self._decide_policy),
            self.web.connect('load-failed', self._load_failed),
            self.web.connect('web-process-terminated', self._process_terminated),
        )
        self.get_content_area().pack_start(self.web, True, True, 0)

        footer = Gtk.Box(spacing=8, margin=8)
        self.status = Gtk.Label(label='Loading editor…', xalign=0, wrap=True)
        close = Gtk.Button(label='Cancel' if insert else 'Close')
        close.connect('clicked', lambda _button: self._close())
        self.save = Gtk.Button(label='Insert Drawing' if insert else 'Save')
        self.save.get_style_context().add_class('suggested-action')
        self.save.set_sensitive(False)
        self.save.connect('clicked', lambda _button: self._save())
        footer.pack_start(self.status, True, True, 0)
        footer.pack_end(self.save, False, False, 0)
        footer.pack_end(close, False, False, 0)
        self.get_content_area().pack_end(footer, False, False, 0)
        self.web.load_uri(ENTRY)

    def _decide_policy(self, _view, decision, kind):
        if kind == WebKit2.PolicyDecisionType.RESPONSE:
            return False
        if kind == WebKit2.PolicyDecisionType.NAVIGATION_ACTION:
            request = decision.get_navigation_action().get_request()
            if request.get_uri() == ENTRY and not self.started:
                self.started = True
                return False
        decision.ignore()
        return True

    def _load_failed(self, _view, _event, _uri, error):
        self._unavailable(f'Could not load the editor: {error.message}')
        return True

    def _process_terminated(self, _view, _reason):
        self._unavailable('The editor stopped. Close the window and reopen the drawing.')

    def _unavailable(self, message):
        self._stop_startup_timer()
        self.ready = False
        self.pending = None
        self.save.set_sensitive(False)
        self.status.set_text(message)

    def _evaluate(self, script):
        self.web.evaluate_javascript(script, -1, None, ENTRY, None, self._evaluated, None)

    def _evaluated(self, view, result, _data):
        try:
            view.evaluate_javascript_finish(result)
        except GLib.Error as error:
            self._unavailable(error.message)

    def _message(self, _manager, result):
        message = json.loads(result.get_js_value().to_string())
        kind = message['kind']
        if kind == 'loaded':
            encoded = json.dumps(self.scene)
            self._evaluate(f'window.zimEditor.load(JSON.parse({encoded})); void 0')
        elif kind == 'ready':
            self._stop_startup_timer()
            self.ready = True
            self.status.set_text('')
            self.save.set_sensitive(True)
        elif kind == 'request-save':
            self._save()
        elif self.pending == 'save' and kind == 'save':
            try:
                self.on_save(message['scene'], message['png'])
            except (OSError, ValueError) as error:
                LOG.warning('Could not save drawing: %s', error)
                self._idle(f'Could not save: {error}')
            else:
                if self.insert:
                    self.response(Gtk.ResponseType.OK)
                else:
                    self._evaluate('window.zimEditor.saved(); void 0')
        elif self.pending == 'save' and kind == 'saved':
            self._idle('Saved · Zim preview updated')
        elif self.pending and kind == 'error':
            action = 'export the preview' if self.pending == 'save' else 'check for unsaved changes'
            self._idle(f'Could not {action}: {message["message"]}')
        elif self.pending == 'close' and kind == 'close-state':
            if not message['dirty'] or self._discard():
                self.response(Gtk.ResponseType.CANCEL)
            else:
                self._idle('')

    def _idle(self, status):
        self.pending = None
        self.save.set_sensitive(True)
        self.status.set_text(status)
        self.web.set_sensitive(True)
        self.web.grab_focus()

    def _save(self):
        if self.ready and not self.pending:
            self.pending = 'save'
            self.save.set_sensitive(False)
            self.status.set_text('Saving…')
            self.web.set_sensitive(False)
            self._evaluate('window.zimEditor.save(); void 0')

    def _delete(self, _window, _event):
        self._close()
        return True

    def _close(self):
        if self.pending:
            return
        if not self.ready:
            self.response(Gtk.ResponseType.CANCEL)
            return
        self.pending = 'close'
        self.save.set_sensitive(False)
        self.web.set_sensitive(False)
        self._evaluate('window.zimEditor.checkClose(); void 0')

    def _discard(self):
        prompt = Gtk.MessageDialog(transient_for=self, modal=True,
                                   message_type=Gtk.MessageType.QUESTION,
                                   text='Discard unsaved changes?')
        prompt.add_button('Keep Editing', Gtk.ResponseType.CANCEL)
        prompt.add_button('Discard Changes', Gtk.ResponseType.YES)
        prompt.set_default_response(Gtk.ResponseType.CANCEL)
        try:
            return prompt.run() == Gtk.ResponseType.YES
        finally:
            prompt.destroy()

    def edit(self):
        def check_startup():
            self.startup_timeout = None
            self._unavailable('The editor did not start. Rebuild and reinstall the offline bundle.')
            return GLib.SOURCE_REMOVE

        self.startup_timeout = GLib.timeout_add_seconds(20, check_startup)
        self.show_all()
        try:
            return self.run() == Gtk.ResponseType.OK
        finally:
            self._stop_startup_timer()
            self.manager.disconnect(self.message_handler)
            self.manager.unregister_script_message_handler('editor')
            for handler in self.web_handlers:
                self.web.disconnect(handler)
            self.web.stop_loading()
            self.destroy()

    def _stop_startup_timer(self):
        if self.startup_timeout is not None:
            GLib.source_remove(self.startup_timeout)
            self.startup_timeout = None

"""Offline live Mermaid diagrams compatible with Zim's image+mermaid format."""

from pathlib import Path

import gi

gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk

from zim.config import String
from zim.gui.insertedobjects import InsertedObjectWidget
from zim.plugins import InsertedObjectTypeExtension, PluginClass, PluginManager
from zim.signals import SignalEmitter, SIGNAL_RUN_FIRST

from .storage import Diagram, attachment_path


DEFAULT_SOURCE = 'flowchart LR\n    A[Start] --> B[Finish]\n'


class MermaidPlugin(PluginClass):
    plugin_info = {
        'name': 'Mermaid (Offline)',
        'description': 'Edit Mermaid diagrams with live previews. Disable the built-in Mermaid Diagram '
                       'Editor before enabling this plugin. No Docker or mmdc required.',
        'author': 'Zim plugin contributors',
    }

    @classmethod
    def check_dependencies(cls):
        try:
            gi.require_version('WebKit2', '4.1')
            from gi.repository import WebKit2  # noqa: F401
            webkit = True
        except (ImportError, ValueError):
            webkit = False
        bundle = Path(__file__).with_name('web').joinpath('index.html').is_file()
        active = PluginManager.insertedobjects.get('image+mermaid')
        compatible = active is None or isinstance(active, MermaidObject)
        return webkit and bundle and compatible, [
            ('WebKitGTK 4.1 (gir1.2-webkit2-4.1)', webkit, True),
            ('Local Mermaid bundle (npm run build:mermaid)', bundle, True),
            ('Built-in Mermaid Diagram Editor disabled', compatible, True),
        ]


class DiagramModel(SignalEmitter):
    __signals__ = {'changed': (SIGNAL_RUN_FIRST, None, ())}

    def __init__(self, attrib, diagram, notebook, page):
        self.attrib = attrib
        self.diagram = diagram
        self.notebook = notebook
        self.page = page

    @property
    def readonly(self):
        return self.notebook.readonly or (self.page is not None and self.page.readonly)


class MermaidObject(InsertedObjectTypeExtension):
    name = 'image+mermaid'
    label = 'Mermaid Diagram'
    object_attr = {'src': String('')}
    is_inline = True

    def model_from_data(self, notebook, page, attrib, data):
        folder = notebook.get_attachments_dir(page)
        preview = attachment_path(folder.path, attrib['src']) if folder else None
        return DiagramModel(attrib, Diagram(preview) if preview else None, notebook, page)

    def data_from_model(self, model):
        return model.attrib, ''

    def create_widget(self, model):
        return DiagramWidget(model)

    def new_model_interactive(self, parent, notebook, page):
        from .editor import Editor

        folder = notebook.get_attachments_dir(page)
        if not folder or notebook.readonly or page.readonly:
            show_error(parent, 'This page does not have a writable attachment folder.')
            raise ValueError('Cannot insert')
        diagram = None

        def save(source, png):
            nonlocal diagram
            diagram = Diagram.new(folder.path)
            diagram.save(source, png, new=True)

        if not Editor(parent, DEFAULT_SOURCE, None, save, insert=True).edit():
            raise ValueError('Insertion cancelled')
        attrib, _data = self.new_object()
        attrib['src'] = './' + diagram.preview.name
        return DiagramModel(attrib, diagram, notebook, page)


class DiagramWidget(InsertedObjectWidget):
    expand = False

    def __init__(self, model):
        super().__init__(widget_style='inline')
        self.model = model
        self.image = Gtk.Image()
        self.image.set_tooltip_text('Mermaid diagram · right-click to edit')
        self.add(self.image)
        self.width = None
        self.pixbuf = None
        self._refresh(model)
        handler = model.connect('changed', self._refresh)
        self.connect('destroy', lambda _widget: model.disconnect(handler))

    def _refresh(self, model):
        try:
            self.pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(model.diagram.preview)) if model.diagram else None
        except GLib.Error:
            self.pixbuf = None
        self._show_preview()

    def set_textview_wrap_width(self, width):
        if width > 0 and width != self.width:
            self.width = width
            self._show_preview()

    def _show_preview(self):
        if self.pixbuf is None:
            self.image.set_from_icon_name('image-missing', Gtk.IconSize.DIALOG)
            return
        pixbuf = self.pixbuf
        if self.width and pixbuf.get_width() > self.width:
            height = max(1, round(pixbuf.get_height() * self.width / pixbuf.get_width()))
            pixbuf = pixbuf.scale_simple(self.width, height, GdkPixbuf.InterpType.BILINEAR)
        self.image.set_from_pixbuf(pixbuf)

    def _editable(self):
        parent = self.get_parent()
        return not self.model.readonly and (not isinstance(parent, Gtk.TextView) or parent.get_editable())

    def populate_popup(self, menu):
        item = Gtk.MenuItem.new_with_mnemonic('_Edit Diagram…')
        item.set_sensitive(self._editable())
        item.connect('activate', lambda _item: self.edit_object())
        menu.append(item)

    def do_button_press_event(self, event):
        if event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS and event.button == 1:
            self.edit_object()
            return True
        return super().do_button_press_event(event)

    def edit_object(self):
        from .editor import Editor

        if not self._editable():
            return
        diagram = self.model.diagram
        if diagram is None:
            show_error(self, 'The diagram does not point to a page attachment.')
            return
        try:
            source = diagram.source.read_text(encoding='utf-8')
        except (OSError, UnicodeError) as error:
            show_error(self, 'Could not open the Mermaid source.', str(error))
            return

        def save(source, png):
            diagram.save(source, png)
            self.model.emit('changed')

        Editor(self, source, diagram.preview, save).edit()


def show_error(parent, message, detail=None):
    dialog = Gtk.MessageDialog(transient_for=parent.get_toplevel(), modal=True,
                               message_type=Gtk.MessageType.ERROR,
                               buttons=Gtk.ButtonsType.CLOSE, text=message)
    if detail:
        dialog.format_secondary_text(detail)
    try:
        dialog.run()
    finally:
        dialog.destroy()

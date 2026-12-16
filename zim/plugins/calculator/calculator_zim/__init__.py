"""An inline, reactive calculator for Zim wiki pages."""

from html import escape

import gi

gi.require_version('Gtk', '3.0')
from gi.repository import GLib, Gtk

from zim.config import String
from zim.gui.insertedobjects import TextViewWidget
from zim.plugins import InsertedObjectTypeExtension, PluginClass

from .engine import decode_source, encode_source, evaluate, syntax_spans


DEFAULT_SOURCE = 'price = 12.50\nquantity = 3\ntotal = price * quantity'
SYNTAX_COLORS = {  # Light and dark editor backgrounds, respectively.
    'number': ('#934718', '#f4ad76'),
    'variable': ('#235c92', '#94c8fb'),
    'function': ('#734093', '#dfb1ff'),
    'operator': ('#416460', '#abcec8'),
    'comment': ('#5c6872', '#a6b0bb'),
}


class CalculatorPlugin(PluginClass):
    plugin_info = {
        'name': 'Calculator',
        'description': 'Insert calculator blocks with live results and local variables.',
        'author': 'Zim plugin contributors',
    }


class CalculatorBuffer(Gtk.TextBuffer):
    def __init__(self, attrib, source, notebook, page):
        super().__init__()
        self.attrib = attrib
        self.notebook = notebook
        self.page = page
        self._source = None
        self._results = None
        self.syntax_tags = {kind: self.create_tag('calculator-' + kind) for kind in SYNTAX_COLORS}
        self.set_text(source)

    def calculation(self):
        source = self.get_text(*self.get_bounds(), True)
        if self._source != source:
            self._source = source
            self._results = evaluate(source)
        return source, self._results


class CalculatorObject(InsertedObjectTypeExtension):
    name = 'calculator'
    label = 'Calculator'
    verb_icon = 'accessories-calculator'
    object_attr = {'version': String('')}

    def new_object(self):
        attrib, _data = super().new_object()
        return attrib, DEFAULT_SOURCE

    def model_from_data(self, notebook, page, attrib, data):
        return CalculatorBuffer(attrib, decode_source(data, attrib['version']), notebook, page)

    def data_from_model(self, buffer):
        source, results = buffer.calculation()
        attrib = buffer.attrib.copy()
        attrib['version'] = '1'
        return attrib, encode_source(source, results)

    def create_widget(self, buffer):
        return CalculatorWidget(buffer)

    def format_html(self, _dumper, attrib, data):
        source = decode_source(data, attrib['version'])
        rows = ['<table class="zim-calculator"><thead><tr><th>Expression</th>'
                '<th>Result</th></tr></thead><tbody>\n']
        for line, result in zip(source.split('\n'), evaluate(source), strict=True):
            rows.append(f'<tr><td><code>{escape(line)}</code></td>'
                        f'<td style="text-align:right"><code>{escape(result.saved_text())}</code></td></tr>\n')
        rows.append('</tbody></table>\n')
        return rows


class CalculatorWidget(TextViewWidget):
    expand = False
    expression_min_width = 250
    result_width = 96

    def __init__(self, buffer):
        super().__init__(buffer)
        self._timer = 0
        self._results = []
        handler = buffer.connect('changed', self._queue_results)
        self.connect('destroy', self._cleanup, handler)
        self.set_editable(True)
        self.view.connect('style-updated', self._update_syntax_colors)
        self._update_syntax_colors(self.view)
        self._show_results()

    @staticmethod
    def _column(title, view, *, right=False):
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        label = Gtk.Label(label=title, xalign=1 if right else 0, margin_start=8, margin_end=8,
                          margin_top=4, margin_bottom=4)
        label.get_style_context().add_class('dim-label')
        column.pack_start(label, False, False, 0)
        column.pack_start(Gtk.Separator(), False, False, 0)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                                    vscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True)
        scroll.add(view)
        column.pack_start(scroll, True, True, 0)
        return column, scroll

    def _init_view(self):
        views = dict(monospace=True, left_margin=8, right_margin=8, top_margin=4, bottom_margin=4,
                     wrap_mode=Gtk.WrapMode.NONE)
        self.view = Gtk.TextView(buffer=self.buffer, accepts_tab=False, **views)
        self.view.get_accessible().set_name('Calculator expressions')
        self.results = Gtk.TextView(editable=False, cursor_visible=False, justification=Gtk.Justification.RIGHT,
                                    has_tooltip=True, **views)
        self.results.get_accessible().set_name('Calculator results')
        self.results.connect('query-tooltip', self._result_tooltip)
        expression, self.expression_scroll = self._column('Expression', self.view)
        result, self.result_scroll = self._column('Result', self.results, right=True)
        body = Gtk.Box()
        body.pack_start(expression, False, False, 0)
        body.pack_start(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL), False, False, 0)
        body.pack_start(result, False, False, 0)
        self.add(body)
        self._expression_source = ''
        self.set_textview_wrap_width(0)

    def set_textview_wrap_width(self, width):
        self._wrap_width = width
        usable = width - 8 if width > 0 else self.expression_min_width + self.result_width
        result = min(self.result_width, max(60, usable // 3))
        limit = max(84, usable - result)
        expression = min(self.expression_min_width, limit)
        if expression < limit and self._expression_source:
            layout = self.view.create_pango_layout('')
            padding = self.view.get_left_margin() + self.view.get_right_margin() + 6
            for line in self._expression_source.split('\n'):
                # Don't lay out an arbitrarily long pasted line just to cap its width.
                layout.set_text(line[:limit], -1)
                expression = max(expression, min(limit, layout.get_pixel_size()[0] + padding))
                if expression == limit:
                    break
        self.expression_scroll.set_size_request(expression, -1)
        self.result_scroll.set_size_request(result, -1)

    def set_editable(self, editable):
        page = self.buffer.page
        super().set_editable(editable and not self.buffer.notebook.readonly and not (page and page.readonly))

    def _queue_results(self, _buffer):
        if self._timer:
            GLib.source_remove(self._timer)
        self._timer = GLib.timeout_add(75, self._show_results)

    def _show_results(self):
        self._timer = 0
        source, self._results = self.buffer.calculation()
        if source != self._expression_source:
            self._highlight(source)
            self._expression_source = source
            self.set_textview_wrap_width(self._wrap_width)
        self.results.get_buffer().set_text('\n'.join('Error' if row.error else row.value for row in self._results))
        return GLib.SOURCE_REMOVE

    def _update_syntax_colors(self, view):
        foreground = view.get_style_context().get_color(Gtk.StateFlags.NORMAL)
        dark = .2126 * foreground.red + .7152 * foreground.green + .0722 * foreground.blue > .55
        for kind, tag in self.buffer.syntax_tags.items():
            tag.set_property('foreground', SYNTAX_COLORS[kind][dark])

    def _highlight(self, source):
        start, end = self.buffer.get_bounds()
        tags = self.buffer.syntax_tags
        for tag in tags.values():
            self.buffer.remove_tag(tag, start, end)
        for kind, first, last in syntax_spans(source):
            self.buffer.apply_tag(tags[kind], self.buffer.get_iter_at_offset(first), self.buffer.get_iter_at_offset(last))

    def _result_tooltip(self, view, x, y, keyboard, tooltip):
        if keyboard:
            buffer = view.get_buffer()
            line = buffer.get_iter_at_mark(buffer.get_insert()).get_line()
        else:
            _, y = view.window_to_buffer_coords(Gtk.TextWindowType.WIDGET, x, y)
            start, _top = view.get_line_at_y(y)
            line = start.get_line()
        if line < len(self._results):
            result = self._results[line]
            if result.error or result.value:
                tooltip.set_text(result.error or result.value)
                return True
        return False

    def _cleanup(self, _widget, handler):
        self.buffer.disconnect(handler)
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

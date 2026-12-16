"""Lightweight syntax highlighting and indentation for GTK diagram editors."""

import re

from gi.repository import Gdk, GLib, Gtk


INDENT = ' ' * 4
MAX_HIGHLIGHT_CHARS = 256 * 1024
MAX_HIGHLIGHT_TOKENS = 12000
COLORS = {  # Light and dark editor backgrounds, respectively.
    'keyword': ('#28588b', '#92c5fa'),
    'directive': ('#754095', '#dfb1ff'),
    'string': ('#386538', '#a8d59b'),
    'arrow': ('#934718', '#f4ad76'),
    'comment': ('#5c6872', '#a6b0bb'),
}
ARROW = r'<[-=.]+|[-=.]+(?:\|?>+|[ox*])|[-=.]{2,}|~{3}'
STRING = r'"(?:\\[^\n]|[^"\\\n])*"?'
MERMAID_KEYWORDS = (
    'graph flowchart sequenceDiagram classDiagram stateDiagram stateDiagram-v2 erDiagram gantt pie journey '
    'gitGraph mindmap timeline quadrantChart requirementDiagram sankey-beta xychart-beta block-beta '
    'architecture-beta kanban packet-beta radar-beta subgraph direction end participant actor autonumber '
    'activate deactivate loop alt opt else par and critical option break rect note title section '
    'class classDef style linkStyle click state namespace accTitle accDescr'
)
PLANTUML_KEYWORDS = (
    'title caption header footer legend endlegend skinparam hide show remove scale left right direction '
    'actor participant boundary control entity database collections queue usecase component interface '
    'abstract class enum object annotation package namespace rectangle folder node cloud frame state '
    'note endnote autonumber activate deactivate return create destroy alt else opt loop par break '
    'critical group end box endbox partition start stop if then elseif endif repeat while endwhile '
    'fork split detach kill'
)


def pattern(comments, directives, keywords):
    words = '|'.join(sorted((re.escape(word) for word in keywords.split()), key=len, reverse=True))
    return re.compile(f'(?P<directive>{directives})|(?P<comment>{comments})|(?P<string>{STRING})|'
                      rf'(?P<arrow>{ARROW})|(?P<keyword>^[ \t]*(?:{words})(?![\w-]))', re.MULTILINE)


SYNTAX = {
    'mermaid': pattern(r'%%[^\n]*', r'%%\{[\s\S]*?(?:\}%%|\Z)|^---[ \t]*$', MERMAID_KEYWORDS),
    'plantuml': pattern(r"/\'[\s\S]*?(?:\'/|\Z)|^[ \t]*\'[^\n]*", r'^[ \t]*(?:@[\w]+|![\w]+)',
                        PLANTUML_KEYWORDS),
}
OUTDENT = re.compile(r' {0,3}\t| {1,4}')


class SourceView(Gtk.TextView):
    def __init__(self, language):
        super().__init__(monospace=True, left_margin=8, right_margin=8,
                         top_margin=6, bottom_margin=6, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.syntax = SYNTAX[language]
        self.pending = 0
        buffer = self.get_buffer()
        self.tags = {kind: buffer.create_tag('diagram-' + kind) for kind in COLORS}
        self.get_accessible().set_description('Ctrl+] indents selected lines; Ctrl+[ outdents them.')
        self.connect('style-updated', self._update_colors)
        self.connect('key-press-event', self._key_press)
        self.changed_handler = buffer.connect('changed', self._queue_highlight)
        self.connect('destroy', self._cleanup)
        self._update_colors(self)

    def _update_colors(self, view):
        foreground = view.get_style_context().get_color(Gtk.StateFlags.NORMAL)
        dark = .2126 * foreground.red + .7152 * foreground.green + .0722 * foreground.blue > .55
        for kind, tag in self.tags.items():
            tag.set_property('foreground', COLORS[kind][dark])

    def _queue_highlight(self, _buffer):
        if self.pending:
            GLib.source_remove(self.pending)
        self.pending = GLib.timeout_add(75, self._highlight)

    def _highlight(self):
        self.pending = 0
        buffer = self.get_buffer()
        start, end = buffer.get_bounds()
        for tag in self.tags.values():
            buffer.remove_tag(tag, start, end)
        limit = buffer.get_iter_at_offset(min(MAX_HIGHLIGHT_CHARS, buffer.get_char_count()))
        source = buffer.get_text(start, limit, True)
        for i, match in enumerate(self.syntax.finditer(source)):
            if i == MAX_HIGHLIGHT_TOKENS:
                break
            buffer.apply_tag(self.tags[match.lastgroup], buffer.get_iter_at_offset(match.start()),
                             buffer.get_iter_at_offset(match.end()))
        return GLib.SOURCE_REMOVE

    def _key_press(self, _view, event):
        modifiers = event.state & Gtk.accelerator_get_default_mod_mask()
        if (self.get_editable() and modifiers == Gdk.ModifierType.CONTROL_MASK
                and event.keyval in (Gdk.KEY_bracketleft, Gdk.KEY_bracketright)):
            self.shift_lines(right=event.keyval == Gdk.KEY_bracketright)
            return True
        return False

    def shift_lines(self, *, right):
        buffer = self.get_buffer()
        selection = buffer.get_selection_bounds()
        if selection:
            start, end = selection
            first, last = start.get_line(), end.get_line()
            if last > first and end.starts_line():
                last -= 1
        else:
            first = last = buffer.get_iter_at_mark(buffer.get_insert()).get_line()

        buffer.begin_user_action()
        try:
            for line in range(first, last + 1):
                start = buffer.get_iter_at_line(line)
                end = start.copy()
                if not end.ends_line():
                    end.forward_to_line_end()
                if right:
                    if not selection or start.compare(end) < 0:
                        buffer.insert(start, INDENT)
                else:
                    # Check at most one indent level, without copying a long line.
                    end = buffer.get_iter_at_offset(min(end.get_offset(), start.get_offset() + len(INDENT)))
                    match = OUTDENT.match(buffer.get_text(start, end, True))
                    if match:
                        end = buffer.get_iter_at_offset(start.get_offset() + match.end())
                        buffer.delete(start, end)
        finally:
            buffer.end_user_action()

    def _cleanup(self, _view):
        self.get_buffer().disconnect(self.changed_handler)
        if self.pending:
            GLib.source_remove(self.pending)
            self.pending = 0

"""Exercise the installed calculator with a temporary Zim notebook."""

from tempfile import TemporaryDirectory
from time import monotonic, sleep
from types import SimpleNamespace

import zim
from zim.formats.html import Dumper as HtmlDumper
from zim.formats.wiki import Parser
from zim.gui.pageview import PageView
from zim.newfs import LocalFolder
from zim.notebook import Notebook, Path, init_notebook
from zim.plugins import PluginManager

from gi.repository import GLib, Gtk


def wait_for(condition):
    deadline = monotonic() + 5
    while monotonic() < deadline:
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)
        if condition():
            return
        sleep(0.01)
    raise AssertionError('Timed out waiting for calculator results')


def text(buffer):
    return buffer.get_text(*buffer.get_bounds(), True)


def tags_at(buffer, token):
    offset = text(buffer).index(token)
    return {tag.get_property('name') for tag in buffer.get_iter_at_offset(offset).get_tags()}


def exercise(folder):
    assert zim.__version__ == '0.76.3'
    assert PluginManager.load_plugin('calculator_zim')
    init_notebook(folder, 'Calculator smoke test')
    notebook = Notebook.new_from_dir(folder)
    page = notebook.get_page(Path('Test'))
    page.parse('wiki', '')
    notebook.store_page(page)

    window = Gtk.Window(default_width=760, default_height=420)
    view = PageView(notebook, SimpleNamespace(open_page=lambda *args: None))
    view.set_page(page)
    window.add(view)
    window.show_all()

    insert = view.get_action_group('pageview').lookup_action('insert_calculator')
    assert insert is not None
    insert.activate(None)
    buffer = view.textview.get_buffer()

    def object_widget():
        return buffer.get_objectanchor(buffer.get_start_iter()).get_widgets()[0]

    widget = object_widget()
    assert text(widget.results.get_buffer()) == '12.50\n3\n37.50'
    assert widget.results.get_justification() == Gtk.Justification.RIGHT
    assert tags_at(widget.buffer, 'price') == {'calculator-variable'}
    assert tags_at(widget.buffer, '12.50') == {'calculator-number'}
    assert tags_at(widget.buffer, '=') == {'calculator-operator'}
    wait_for(lambda: widget.get_allocated_width() > 1)
    assert widget.get_allocated_width() < view.textview.get_allocated_width() * 0.6
    widget.set_textview_wrap_width(240)
    assert widget.expression_scroll.get_size_request().width < widget.expression_min_width
    widget.set_textview_wrap_width(view.textview.get_allocated_width())
    short_source = text(widget.buffer)
    short_width = widget.expression_scroll.get_size_request().width
    widget.buffer.set_text(short_source + '\nlong_total = price * quantity + 100 + 200 + 300 + 400')
    wait_for(lambda: text(widget.results.get_buffer()).endswith('1037.50'))
    assert widget.expression_scroll.get_size_request().width > short_width
    adjustment = widget.expression_scroll.get_hadjustment()
    wait_for(lambda: adjustment.get_upper() <= adjustment.get_page_size() and adjustment.get_page_size() > short_width)
    widget.buffer.set_text(short_source)
    widget.buffer.set_text(text(widget.buffer).replace('quantity = 3', 'quantity = 4'))
    wait_for(lambda: text(widget.results.get_buffer()).endswith('50.00'))
    widget.buffer.set_text(text(widget.buffer) + '\n1 / 0\n# <safe>\n2^3\nsqrt(9 # typing')
    wait_for(lambda: tags_at(widget.buffer, 'sqrt') == {'calculator-function'})
    assert tags_at(widget.buffer, '# typing') == {'calculator-comment'}
    widget.buffer.set_text(text(widget.buffer).removesuffix('sqrt(9 # typing'))
    # Save immediately, without waiting for the preview debounce.
    view.save_changes()
    saved = page.source_file.read()
    assert '{{{calculator:' in saved
    assert 'total = price * quantity\t⇒ 50.00' in saved
    assert '1 / 0\t⇒ Error: division by zero' in saved
    assert '2^3\t⇒ 8' in saved

    # Reload wiki data containing a stale result. Formulas must still win.
    buffer.set_parsetree(Parser().parse(saved.replace('⇒ 50.00', '⇒ 9999'), file_input=True))
    widget = object_widget()
    assert text(widget.results.get_buffer()) == '12.50\n4\n50.00\nError\n\n8\n'
    assert widget._results[3].error == 'division by zero'
    assert text(widget.buffer).endswith('# <safe>\n2^3\n')
    assert tags_at(widget.buffer, '# <safe>') == {'calculator-comment'}
    view.textview.set_editable(False)
    assert not widget.view.get_editable()
    html = ''.join(HtmlDumper().dump(buffer.get_parsetree()))
    assert '<table class="zim-calculator">' in html and '&lt;safe&gt;' in html and '50.00' in html
    window.destroy()


if __name__ == '__main__':
    with TemporaryDirectory() as directory:
        exercise(LocalFolder(directory))
    print('Calculator GTK smoke test passed: insertion, live results, wiki round-trip, and HTML export')

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree

from chart import COLORS, render_chart, render_table, y_grid
from columns import fit_columns
from data import attachment, import_csv, parse_csv, read_bytes


class CsvTest(unittest.TestCase):
    def test_column_widths_fit_titles_with_moderate_overflow(self):
        self.assertEqual(fit_columns((90, 160, 250), {}, 420), (96, 160, 250))
        self.assertEqual(fit_columns((60, 60, 220), {}, 280), (64, 64, 220))
        self.assertEqual(fit_columns((90, 160, 700), {}, 420), (90, 160, 275))
        self.assertEqual(fit_columns((90, 160, 700), {'1': 125}, 420), (90, 125, 310))
        self.assertEqual(fit_columns((90, 160, 700), {'1': 400}, 200), (64, 400, 64))

    def test_reads_bom_quotes_and_multiline_cells(self):
        table = parse_csv('\ufeffDate,Note\n2026-04-15,"first,\nsecond"\n'.encode())
        self.assertEqual(table.headers, ('Date', 'Note'))
        self.assertEqual(table.rows, (('2026-04-15', 'first,\nsecond'),))

    def test_header_separator_and_encoding_overrides(self):
        table = parse_csv('été;12,5\nseul\n'.encode('cp1252'), 'semicolon', False, 'windows-1252')
        self.assertEqual(table.headers, ('Column 1', 'Column 2'))
        self.assertEqual(table.rows, (('été', '12,5'), ('seul', '')))
        self.assertEqual(parse_csv(b'A\tB\n1\t2\n').headers, ('A', 'B'))

    def test_chart_supports_dates_series_colors_and_escapes_labels(self):
        table = parse_csv(b'Date;A<&;B\n2026-04-15;1,5;2\n2026-04-17;3,5;4\n')
        plot = render_chart(table, 0, (1, 2), decimal_comma=True)
        chart = plot.svg
        svg = ElementTree.fromstring(chart)
        grid = svg.findall('.//{http://www.w3.org/2000/svg}path')
        self.assertTrue(any(' h ' in line.attrib['d'] for line in grid))
        self.assertTrue(any(' v ' in line.attrib['d'] for line in grid))
        labels = [node.text for node in svg.findall('.//{http://www.w3.org/2000/svg}text')]
        self.assertEqual(labels.count('2026-04-15'), 1)
        self.assertIn('0', labels)
        self.assertIn('A&lt;&amp;', chart)
        for color in COLORS[:2]:
            self.assertIn(f'stroke="{color}"', chart)
        self.assertIn('<circle', render_chart(table, 0, (2,), kind='scatter').svg)
        bars = render_chart(table, 0, (2,), kind='bar')
        self.assertNotIn('<polyline', bars.svg)
        self.assertIn('<th scope="col">A&lt;&amp;</th>', render_table(table))
        first, second = plot.rows[:2]
        self.assertEqual(plot.row_at(first.x + (second.x - first.x) / 4).label,
                         'Date: 2026-04-15\nA<&: 1,5\nB: 2')
        self.assertEqual(bars.row_at(bars.bounds[0]).label, 'Date: 2026-04-15\nB: 2')

    def test_y_grid_uses_regular_multiples_of_zero_and_covers_values(self):
        for low, high in ((2, 90), (-90, -2), (-2, 5), (0, 0)):
            with self.subTest(low=low, high=high):
                levels = y_grid(low, high)
                self.assertIn(0, levels)
                self.assertLessEqual(levels[0], low)
                self.assertGreaterEqual(levels[-1], high)
                step = levels[1] - levels[0]
                for left, right in zip(levels, levels[1:]):
                    self.assertAlmostEqual(right - left, step)

    def test_no_numeric_series_reports_an_error(self):
        table = parse_csv(b'X,Y\nA,B\n')
        with self.assertRaisesRegex(ValueError, 'No rows'):
            render_chart(table, 0, (1,))

    def test_replace_preserves_attachment_reference_and_other_files(self):
        with TemporaryDirectory() as directory:
            unrelated = Path(directory) / 'other.csv'
            unrelated.write_bytes(b'other')
            name = import_csv(directory, b'first')
            self.assertEqual(import_csv(directory, b'second', name), name)
            self.assertEqual(read_bytes(attachment(directory, name)), b'second')
            with self.assertRaisesRegex(ValueError, 'Invalid CSV attachment'):
                import_csv(directory, b'bad', '../other.csv')
            self.assertEqual(unrelated.read_bytes(), b'other')

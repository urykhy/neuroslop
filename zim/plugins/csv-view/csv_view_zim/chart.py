"""Produce the same self-contained SVG for the Zim preview and HTML export."""

from bisect import bisect_left
from dataclasses import dataclass
from datetime import datetime, timezone
from html import escape
from math import ceil, floor, log10

if __package__:
    from .data import MAX_SERIES, date_value, number
else:  # The unit runner imports pure modules without loading Zim or GTK.
    from data import MAX_SERIES, date_value, number


COLORS = ('#2563aa', '#bb4d26', '#21805e', '#8551ac', '#9c6412', '#b13b71', '#177785', '#5963a8')
MAX_POINTS = 1000
CHART_WIDTH = 720


def chart_height(series_count):
    return 340 + 18 * ((min(MAX_SERIES, max(1, series_count)) + 2) // 3)


@dataclass(frozen=True)
class ChartRow:
    x: float
    label: str


@dataclass(frozen=True)
class Chart:
    svg: str
    rows: tuple[ChartRow, ...]
    bounds: tuple[int, int, int, int]

    def row_at(self, x):
        stop = bisect_left(self.rows, x, key=lambda row: row.x)
        if stop == 0:
            return self.rows[0]
        if stop == len(self.rows) or x - self.rows[stop - 1].x <= self.rows[stop].x - x:
            return self.rows[stop - 1]
        return self.rows[stop]


def y_grid(low, high):
    low, high = min(low, 0), max(high, 0)
    if low == high:
        high = 1
    target = max((high - low) / 5, 1e-300)
    magnitude = 10.0 ** floor(log10(target))
    step = next(multiple * magnitude for multiple in (1, 2, 2.5, 5, 10, 20)
                if multiple * magnitude >= target)
    first, last = floor(low / step), ceil(high / step)
    return tuple(i * step for i in range(first, last + 1))


def render_chart(table, x, ys, kind='line', axis='auto', decimal_comma=False):
    if kind not in ('line', 'scatter', 'bar'):
        kind = 'line'
    columns = len(table.headers)
    if not 0 <= x < columns:
        raise ValueError('Choose an X column.')
    ys = tuple(dict.fromkeys(i for i in ys if 0 <= i < columns and i != x))[:MAX_SERIES]
    if not ys:
        raise ValueError('Choose at least one Y column.')

    labels = [row[x].strip() for row in table.rows]
    numbers = [number(label, decimal_comma) for label in labels]
    dates = [date_value(label) for label in labels]
    if axis == 'auto':
        if any(value is not None for value in numbers) and all(not label or value is not None for label, value in zip(labels, numbers)):
            axis = 'number'
        elif any(value is not None for value in dates) and all(not label or value is not None for label, value in zip(labels, dates)):
            axis = 'date'
        else:
            axis = 'category'
    values = numbers if axis == 'number' else dates if axis == 'date' else list(range(len(labels)))
    series = []
    for column, color in zip(ys, COLORS):
        points = []
        for i, (value, row) in enumerate(zip(values, table.rows)):
            if value is not None and (y := number(row[column], decimal_comma)) is not None:
                points.append((value, y, i))
        if points:
            series.append((table.headers[column], color, sorted(points, key=lambda point: point[0])))
    if not series:
        raise ValueError('No rows have usable values for the selected axes.')

    xmin = min(points[0][0] for _, _, points in series)
    xmax = max(points[-1][0] for _, _, points in series)
    ymin = min(y for _, _, points in series for _, y, _ in points)
    ymax = max(y for _, _, points in series for _, y, _ in points)
    levels = y_grid(ymin, ymax)
    ymin, ymax = levels[0], levels[-1]
    # Apply scaling only at draw time; finite input bounds keep arithmetic finite.
    width, height = CHART_WIDTH, chart_height(len(ys))
    left, top, plot_width, plot_height = 78, 20, 604, 252
    bottom = top + plot_height
    xpad = 12 if kind == 'bar' else 0

    def px(value):
        return (left + plot_width / 2 if xmax == xmin else
                left + xpad + (value - xmin) / (xmax - xmin) * (plot_width - 2 * xpad))

    def py(value):
        return top + plot_height / 2 if ymax == ymin else bottom - (value - ymin) / (ymax - ymin) * plot_height

    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" role="img" width="{width}" height="{height}" '
           f'viewBox="0 0 {width} {height}" style="max-width:100%;height:auto">',
           '<title>CSV chart</title><rect width="100%" height="100%" fill="#fff"/>',
           '<g font-family="sans-serif" font-size="12" fill="#303b45">']

    def text(x, y, label, align='start'):
        svg.append(f'<text x="{x:.2f}" y="{y:.2f}" text-anchor="{align}">{escape(label)}</text>')

    for level in levels:
        value = 0 if not level else level
        y = py(value)
        stroke = 'stroke="#85929d" stroke-width="1.5"' if value == 0 else 'stroke="#dde4ea"'
        svg.append(f'<path d="M {left} {y:.2f} h {plot_width}" {stroke}/>')
        text(left - 8, y + 4, f'{value:.4g}', 'end')
    ticks = [xmin + (xmax - xmin) * i / 4 for i in range(5)]
    whole_days = axis == 'date' and all(value is None or value % 86400 == 0 for value in values)
    if whole_days:
        ticks = [round(value / 86400) * 86400 for value in ticks]
    elif axis == 'category':
        ticks = [round(value) for value in ticks]
    for value in dict.fromkeys(ticks):
        if axis == 'date':
            span = xmax - xmin
            stamp = datetime.fromtimestamp(value, timezone.utc)
            if whole_days or span >= 4 * 86400:
                label = stamp.strftime('%Y-%m-%d')
            elif span >= 3600:
                label = stamp.strftime('%m-%d %H:%M')
            else:
                label = stamp.strftime('%H:%M:%S')
        elif axis == 'number':
            label = f'{value:.4g}'
        else:
            label = labels[value][:19]
        tick_x = px(value)
        svg.append(f'<path d="M {tick_x:.2f} {top} v {plot_height}" stroke="#dde4ea"/>')
        text(tick_x, bottom + 21, label, 'middle')
    text(left + plot_width / 2, bottom + 43, table.headers[x][:75], 'middle')

    bar_width = min(18, plot_width / max(1, max(len(points) for _, _, points in series)) / len(series) * .8)
    inspected = {}
    selected_columns = (x, *ys)

    def inspect(row_index, position):
        if row_index not in inspected:
            row = table.rows[row_index]
            label = '\n'.join(f'{table.headers[column]}: {row[column].strip() or "—"}'
                              for column in selected_columns)
            inspected[row_index] = ChartRow(position, label)
        return inspected[row_index].label

    for i, (title, color, points) in enumerate(series):
        legend_x, legend_y = left + i % 3 * 201, bottom + 64 + i // 3 * 18
        svg.append(f'<rect x="{legend_x}" y="{legend_y - 9}" width="10" height="10" fill="{color}"/>')
        text(legend_x + 16, legend_y, title[:25])
        limit = min(MAX_POINTS, len(points))
        if limit < len(points):
            points = [points[round(i * (len(points) - 1) / (limit - 1))] for i in range(limit)]
        mapped = [(px(x), py(y), inspect(index, px(x))) for x, y, index in points]
        if kind == 'line' and len(mapped) > 1:
            coords = ' '.join(f'{x:.2f},{y:.2f}' for x, y, _ in mapped)
            svg.append(f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="2"/>')
        if kind == 'bar':
            zero = py(0)
            for x, y, label in mapped:
                start = x + (i - len(series) / 2) * bar_width
                bar_top = min(y, zero)
                bar_height = max(1, abs(y - zero))
                svg.append(f'<rect x="{start:.2f}" y="{bar_top:.2f}" width="{bar_width:.2f}" '
                           f'height="{bar_height:.2f}" fill="{color}"><title>{escape(label)}</title></rect>')
        else:
            markers = kind != 'line' or len(mapped) == 1
            fill, radius = (color, 3) if markers else ('transparent', 6)
            for x, y, label in mapped:
                svg.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{radius}" fill="{fill}">'
                           f'<title>{escape(label)}</title></circle>')
    svg.append('</g></svg>')
    rows = tuple(sorted(inspected.values(), key=lambda row: row.x))
    return Chart(''.join(svg), rows, (left, top, left + plot_width, bottom))


def render_table(table):
    header = ''.join(f'<th scope="col">{escape(name)}</th>' for name in table.headers)
    rows = ''.join('<tr>' + ''.join(f'<td>{escape(value)}</td>' for value in row) + '</tr>\n' for row in table.rows)
    return f'<table class="zim-csv"><thead><tr>{header}</tr></thead><tbody>\n{rows}</tbody></table>'

"""OCR for receipts that print price × quantity and line amount as item anchors."""

from collections import Counter, defaultdict
from dataclasses import replace
from decimal import Decimal
from statistics import median
from types import SimpleNamespace
import re

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

from package_measure import ocr_package_size, without_ocr_measure
from receipt_layout import AMOUNT, QTY, as_kopecks, fold, is_footer, is_tax, preferred_size, read_lines


EXPRESSION = re.compile(fr'({AMOUNT})([*×xх%]|[849](?=1\b))?({QTY})', re.I)
LINE_AMOUNT = re.compile(fr'(?<![\d.,])({AMOUNT})[.,]*$')
TAX_LABEL = re.compile(r'^\W*(?:[нпч4][дтао]?[сг]|на|ig)\s*(?:\d{1,2}\s*%|[sз5][z27%]|№|\d{1,2}\s*[=—-])', re.I)
UNIT = re.compile(r'\b(кг|шт|ш[пт]|wt|wr|ит|ut|kg|л|l|г)\b', re.I)
HEADER = re.compile(r'\b[а-я]{0,3}ссов\w*\s+чек|онлайн\s*[-–]\s*касса', re.I)
TEXT_PRICE = re.compile(fr'(?<!\d)({AMOUNT})\s*[*×xх%]\s*({QTY})\s*'
                        fr'(шт|шп|кг|г|л|мл|pcs|kg|wt|ut)?\s*\.?\s*(=)?\s*({AMOUNT})\s*[|—.]*$', re.I)
QTY_FIRST = re.compile(fr'(?<![\d.,])({QTY})\s*[*×xх]\s*({AMOUNT})\s*=\s*({AMOUNT})[АБВГДЕAB]?[ |—.]*$', re.I)
SKU = re.compile(r'^\W*(?:[\[({][^\s\])}]{1,3}[\])}]?\s+)?(?:\d\s*){7,18}(?=\W|[а-яa-z])', re.I)


def text_items(text):
    """Fast path for readable receipts with wrapped or inline product names."""
    items, names = [], []
    for raw in text.splitlines():
        line = raw.strip()
        probe = SimpleNamespace(text=line)
        if is_footer(probe):
            break
        row = TEXT_PRICE.search(line)
        reversed_row = QTY_FIRST.search(line)
        if reversed_row or row and (row[3] or row[4]):
            if reversed_row:
                row = reversed_row
                qty_text, price_text, total_text = row.groups()
                printed_unit = ''
            else:
                price_text, qty_text, printed_unit, _, total_text = row.groups()
            head = line[:row.start()].strip()
            tax_prefix = is_tax(SimpleNamespace(text=head)) or TAX_LABEL.match(fold(head))
            parts = [*names, head] if head and not tax_prefix else names
            name = re.sub(r'^\d{1,3}[.)]?\s+', '', ' '.join(parts)).strip()
            if reversed_row:
                name = SKU.sub('', name).strip(' .,-')
            price, total = as_kopecks(price_text), as_kopecks(total_text)
            qty = Decimal(qty_text.replace(',', '.'))
            if name and qty > 0 and abs(price * qty - total) <= (1 if qty % 1 else 0):
                unit = {'kg': 'кг', 'г': 'г', 'л': 'л', 'мл': 'мл', 'кг': 'кг'}.get((printed_unit or '').lower(), 'шт' if qty % 1 == 0 else '')
                size = ocr_package_size(name)
                items.append(dict(name=without_ocr_measure(name, size)[:250], quantity=format(qty.normalize(), 'f'),
                                  unit=unit, unit_price=price, total=total, category='Другое', package_size=size))
            names = []
        elif HEADER.search(fold(line)) or re.search(AMOUNT, line) and re.search(r'[*×xх]\s*\d', line):
            names = []
        elif line and not is_tax(probe) and not TAX_LABEL.match(fold(line)) and re.search(r'[a-zа-яё]{2}', line, re.I):
            names = [line] if re.match(r'^\d{1,3}[.)]?\s+\D', line) else [*names[-2:], line]
    return items


def slopes(gray, half=False):
    """Estimate changing text slope from local horizontal ink projections."""
    width = 250 if half else 350
    sample = gray.resize((width, round(gray.height * width / gray.width)))
    w, h = sample.size
    if half:
        # Shorter lines need a larger vertical window and stronger weight on
        # dense projections. Ignore the shadow near the edge of the paper.
        ink = sample.point(lambda v: 255 if v < 165 else 0).load()
    else:
        ink = ImageChops.subtract(sample.filter(ImageFilter.GaussianBlur(2)), sample).load()
    radius = round(w * (.65 if half else .34))
    columns = range(16, w - (32 if half else 19), 2)
    power = 3 if half else 2
    shifts = [(offset, [round(offset * (x / w - .5)) for x in range(w)]) for offset in range(-54, 57, 2)]
    nodes = []
    for middle in range(0, h + 1, max(24, round(w * .16))):
        points = [(x, y - middle + radius + 30) for y in range(max(0, middle - radius), min(h, middle + radius))
                  for x in columns if ink[x, y] > 22]
        best, value = 0, 0
        for offset, shift in shifts:
            projection = [0] * (2 * radius + 64)
            for x, y in points:
                projection[y - shift[x]] += 1
            score = sum(c ** power for c in projection) - len(points) * abs(offset) * .10
            if score > value:
                best, value = offset, score
        scale = gray.width / w
        nodes.append((min(gray.height, round(middle * scale)), best * scale))
    if nodes[-1][0] != gray.height:
        nodes.append((gray.height, nodes[-1][1]))
    return nodes


def unfold(gray):
    """Let the two sides tilt independently while keeping the spine continuous."""
    mid = gray.width // 2
    mesh = []
    for left, right, direction in ((0, mid, -1), (mid, gray.width, 0)):
        nodes = slopes(gray.crop((left, 0, right, gray.height)), half=True)
        smooth = [(y, median(s for z, s in nodes if abs(z - y) < mid * .45)) for y, _ in nodes]
        for (a, sa), (b, sb) in zip(smooth, smooth[1:]):
            if b > a:
                mesh.append(((left, a, right, b),
                             (left, a + direction * sa, left, b + direction * sb,
                              right, b + (direction + 1) * sb, right, a + (direction + 1) * sa)))
    return gray.transform(gray.size, Image.Transform.MESH, mesh, Image.Resampling.BICUBIC, fillcolor=255)


def flatten(gray):
    nodes = slopes(gray)
    mesh = [((0, a, gray.width, b), (0, a - sa / 2, 0, b - sb / 2,
                                   gray.width, b + sb / 2, gray.width, a + sa / 2))
            for (a, sa), (b, sb) in zip(nodes, nodes[1:]) if b > a]
    return gray.transform(gray.size, Image.Transform.MESH, mesh, Image.Resampling.BICUBIC, fillcolor=255), nodes


def row_y(y, x, width, nodes):
    for (a, sa), (b, sb) in zip(nodes, nodes[1:]):
        if y <= b:
            return y - (sa + (sb - sa) * (y - a) / max(1, b - a)) * (x / width - .5)
    return y


def expression(text):
    """Recognize explicit multiplication, plus a clipped operator for cross-checking."""
    match = EXPRESSION.fullmatch(re.sub(r'\s+', '', text).strip('.,='))
    if not match:
        return None
    price, op, qty = match.groups()
    if not qty or (not op and len(qty) != 1):
        return None
    return as_kopecks(price), Decimal(qty.replace(',', '.')), op in ('*', '×', 'x', 'х', '%')


def evidence_rows(prices, amounts, glyph):
    """Choose arithmetic-consistent rows. Inferred quantity requires two printed amounts."""
    groups = []
    for entry in sorted(prices, key=lambda v: v[0]):
        if groups and entry[0] - groups[-1][0][0] < .65 * glyph:
            groups[-1].append(entry)
        else:
            groups.append([entry])
    rows = []
    for group in groups:
        center = median(p[0] for p in group)
        totals = {a for y, a in amounts if abs(y - center) <= glyph * .8}
        votes = defaultdict(int)
        for _, _, price, qty, explicit in group:
            if price <= 0 or qty <= 0:
                continue
            for total in totals:
                if abs(price * qty - total) <= (1 if qty % 1 else 0):
                    votes[(price, qty, total)] += 4 if explicit else 2
                elif not explicit and total == price:
                    votes[(price, Decimal(1), total)] += 1
            if explicit and not totals and (price * qty) % 1 == 0:
                votes[(price, qty, int(price * qty))] += 1
        ranked = sorted(votes, key=votes.get, reverse=True)
        if ranked and votes[ranked[0]] >= 2 and (len(ranked) == 1 or votes[ranked[0]] > votes[ranked[1]]):
            price, qty, total = ranked[0]
            rows.append((center, median(p[1] for p in group), price, qty, total, total not in totals))
    return rows


CYRILLIC_SHAPES = str.maketrans('abcehkmoptxy', 'авсенкмортху')


def join_wrapped(parts, known_word):
    """Repair mid-word wrapping only when the joined spelling is unambiguous."""
    joined = ''
    for part in parts:
        left = re.search(r'\b([а-яё]{2,3})$', joined, re.I)
        right = re.match(r'^([а-яёa-z*#]{4,})(?=\s|[,.;]|$)', part, re.I)
        if known_word and left and right:
            tail = right[1].lower().translate(CYRILLIC_SHAPES)
            head = left[1].lower()
            holes = len(re.findall(r'[*#]', tail))
            if holes <= 1 and not known_word(tail):
                stem = head + tail
                candidates = [stem] if holes == 0 else [re.sub(r'[*#]', c, stem) for c in 'абвгдеёжзийклмнопрстуфхцчшщъыьэюя']
                valid = [word for word in candidates if known_word(word)]
                if len(valid) == 1:
                    joined = joined[:left.start()] + valid[0] + part[right.end():]
                    continue
        joined = f'{joined} {part}'.strip()
    return joined


def clean_name(lines, known_word=None):
    parts = []
    for line in lines:
        text = line.text
        if HEADER.search(fold(text)) or is_tax(line) or TAX_LABEL.match(fold(text)) or is_footer(line):
            continue
        # A price expression can share the last name line.
        text = re.split(fr'\s+(?={AMOUNT}\s*[*×xх%])', text, maxsplit=1, flags=re.I)[0]
        if not re.search(r'[a-zа-яё]{2}', text, re.I):
            continue
        if re.fullmatch(r'[\W\d]*(?:шт|ш[пт]|wt|wr|ит|ut|кг)[\W\d.,=]*', text, re.I):
            continue
        parts.append(text.strip(' |~`=-—_'))
    # A thin scrap of the preceding header can appear before the printed index.
    joined = re.sub(r'\s+([,;])', r'\1', join_wrapped(parts, known_word).replace('‚', ','))
    joined = re.sub(r'(?<=[a-zа-яё])([,;])(?=[a-zа-яё])', r'\1 ', joined, flags=re.I)
    return re.sub(r'^(?:[a-zа-яё]\s+)?\d{1,3}(?:[.)]\s*|\s+)(?=[a-zа-яё])', '', joined, flags=re.I).strip()[:250]


def proofread_name(name, references, known_word):
    """Fix unknown OCR words only if another aligned read saw a close known word."""
    if not known_word:
        return name
    tokens = re.split(r'([\s/-]+)', name)
    variants = [re.split(r'([\s/-]+)', ref) for ref in references]
    # A bad read can leave one trailing token where the selected read found a size.
    variants = [row for row in variants if len(row) - len(tokens) in (0, 2)
                and [x.strip() for x in row[1:len(tokens):2]] == [x.strip() for x in tokens[1::2]]]
    for i in range(0, len(tokens), 2):
        observed = tokens[i].lower()
        if not re.fullmatch('[а-яё]{4,}', observed) or known_word(observed):
            continue
        choices = {row[i].lower() for row in variants if len(row[i]) == len(observed)
                   and re.fullmatch('[а-яё]+', row[i], re.I) and known_word(row[i].lower())
                   and sum(a != b for a, b in zip(observed, row[i].lower())) == 1}
        if len(choices) == 1:
            tokens[i] = choices.pop()
    return ''.join(tokens)


def sentence_case(name):
    # Russian receipt printers often use all caps or produce arbitrary casing.
    # Keep Latin brands and tokens containing digits unchanged.
    name = re.sub(r'(?<!\w)[а-яё]+(?!\w)', lambda m: m[0].lower(), name, flags=re.I)
    return name[:1].upper() + name[1:]


def reconcile_words(primary, alternate, extra, known_word):
    """Use aligned reads to resolve letters without replacing unseen words."""
    words = primary.words
    reads = [line.words for line in (primary, alternate, extra) if line and len(line.words) == len(words)]
    result = []
    for i, word in enumerate(words):
        candidates = [row[i].text for row in reads]
        votes = Counter(w.lower() for w in candidates)
        winning, count = votes.most_common(1)[0]
        value = next(w for w in candidates if w.lower() == winning) if count >= 2 else word.text
        if known_word and re.fullmatch('[a-z]{3,}', value, re.I):
            # Prefer a close Cyrillic reading over a run of Latin look-alikes.
            shape = value.lower().translate(CYRILLIC_SHAPES)
            found = {w for w in candidates if re.fullmatch('[а-яё]+', w, re.I) and len(w) == len(shape)
                     and sum(a != b for a, b in zip(w.lower(), shape)) <= 1 and known_word(w.lower())}
            if len(found) == 1:
                value = found.pop()
        result.append(replace(word, text=value))
    return replace(primary, words=tuple(result))


def trace_name_lines(image, glyph):
    """Follow each line's ink across a curved crop rather than OCR mixed baselines."""
    w, h = image.size
    steps = list(range(round(w * .06), w, max(1, round(glyph * 1.35))))
    if len(steps) < 3 or h < glyph:
        return []
    radius = round(glyph * .88)
    mask = image.point(lambda value: int(value < 158)).load()
    profiles = [[sum(mask[x, y] for x in range(max(0, at - radius), min(w, at + radius)))
                 for y in range(h)] for at in steps]
    origin = min(range(len(steps)), key=lambda i: abs(steps[i] - w * .16))
    profile = profiles[origin]
    if not max(profile):
        return []
    bands, start = [], None
    for y, ink in enumerate([*profile, 0]):
        if ink >= max(profile) * .12:
            start = y if start is None else start
        elif start is not None:
            if glyph * .36 <= y - start <= glyph * 1.5:
                bands.append((y + start) // 2)
            start = None
    if not 1 <= len(bands) <= 4:
        return []

    result, previous = [], None
    for anchor in bands:
        centers = {origin: anchor}
        for direction in (-1, 1):
            end = len(steps) if direction == 1 else -1
            for i in range(origin + direction, end, direction):
                last = centers[i - direction]
                trend = (last - centers.get(i - direction * 2, last)) * .6
                predicted = last + max(-glyph * .14, min(glyph * .14, trend))
                r = round(glyph * .45)
                hist = profiles[i]

                def score(y):
                    middle = sum(hist[max(0, y - r):y + r])
                    fringe = sum(hist[max(0, y - r - 8):max(0, y - r)]) + sum(hist[y + r:y + r + 8])
                    return middle - .2 * fringe - abs(y - predicted) * 3.6

                low = min(h - 1, max(0, round(predicted - glyph * .25),
                                     round(previous[i] + glyph * .88) if previous else 0))
                high = min(h - 1, max(low, round(predicted + glyph * .25)))
                centers[i] = max(range(low, high + 1), key=score)
        edges = [0, *steps, w]
        ys = [centers[0], *(centers[i] for i in range(len(steps))), centers[len(steps) - 1]]
        r = max(1, round(glyph * .54))
        mesh = [((a, 0, b, 2 * r), (a, y - r, a, y + r, b, z + r, b, z - r))
                for a, b, y, z in zip(edges, edges[1:], ys, ys[1:]) if b > a]
        straight = image.transform((w, 2 * r), Image.Transform.MESH, mesh, Image.Resampling.BICUBIC, fillcolor=255)
        # Remove the photograph edge before recognition; keep the printed index.
        ink = straight.load()
        columns = [x for x in range(round(w * .022), w)
                   if sum(ink[x, y] < 165 for y in range(straight.height)) >= glyph * .22]
        if columns:
            result.append(straight.crop((max(round(w * .022), columns[0] - 8), 0,
                                         min(w, columns[-1] + 9), straight.height)))
        previous = centers
    return result


def confirmed_payment(lines, amounts, glyph, item_sum):
    """Require a printed payment and an independent column read at the same height."""
    for line in lines:
        # A later product, tax or split tender can also end in =amount.
        match = re.fullmatch(r'([^\d=]{0,40})=\s*(\d{1,8}[.,]\s*\d{2})\s*', line.text)
        if not match or UNIT.search(match[1]) or as_kopecks(re.sub(r'\s', '', match[2])) != item_sum:
            continue
        if any(value == item_sum and abs(y - line.center) < glyph * .8 for y, value in amounts):
            return True
    return False


def block_items(gray, work, run, known_word=None, *, folded=False):
    """Read labels and amounts independently, and match by height and arithmetic."""
    gray = gray.copy()
    gray.thumbnail((1550, 3900))
    w, h = gray.size
    if w < 200 or h < 300:
        return [], '', None
    background = gray.resize((max(1, w // 8), max(1, h // 8))).filter(ImageFilter.GaussianBlur(6))
    normalized = ImageChops.subtract(gray, background.resize(gray.size, Image.Resampling.BICUBIC), offset=230)
    normalized = normalized.point(lambda v: min(255, max(0, (v - 118) * 3)))

    def scan(name, image, box, numeric=False, mode='6', border=(12, 12, 12, 12)):
        path = work / f'blocks-{name}.png'
        x, y = box[:2]
        ImageOps.expand(image.crop(box), border=border, fill=255).save(path)
        args = ['-c', 'tessedit_char_whitelist=0123456789.,*='] if numeric else []
        return read_lines(run([str(path), 'stdout', '-l', 'eng' if numeric else 'rus+eng',
                               '--psm', mode, *args, 'tsv']), x - border[0], y - border[1])

    if folded:
        flat = unfold(normalized)
        nodes = []
        # Stay in the rectified coordinate system. Vary crop margins to
        # separate price expressions from package sizes and unit labels.
        strips = (('price', flat, True, .53, .69, 'price'),
                  ('flat-price', flat, True, .54, .71, 'price'),
                  ('amount', flat, True, .80, .97, 'total'),
                  ('flat-amount', flat, True, .81, .96, 'total'))
    else:
        flat, nodes = flatten(normalized)
        strips = (('price', normalized, False, .55, .755, 'price'),
                  ('flat-price', flat, True, .48, .82, 'price'),
                  ('amount', normalized, False, .84, .983, 'total'),
                  ('flat-amount', flat, True, .78, .995, 'total'))
    page = scan('page', flat, (round(w * .015), 0, round(w * .99), h))
    if not page:
        return [], '', None
    # The page pass can also supply expressions outside the numeric strips.
    prices, amounts, heights = [], [], []
    for name, image, corrected, left, right, kind in strips:
        for line in scan(name, image, (round(left * w), round(.04 * h), round(right * w), round(.94 * h)), True):
            x = line.words[0].x
            y = line.center if corrected else row_y(line.center, (x + line.words[-1].right) / 2, w, nodes)
            if kind == 'price':
                reads = [expression(word.text.rsplit('=', 1)[-1]) for word in line.words]
                value = next((v for v in reads if v), None) or expression(line.text.rsplit('=', 1)[-1])
                if value:
                    prices.append((y, x, *value))
                    heights.append(line.bottom - line.top)
            else:
                match = LINE_AMOUNT.search(line.text.replace(' ', '').rsplit('=', 1)[-1])
                if match:
                    amounts.append((y, as_kopecks(match[1])))
    column_amounts = amounts.copy()
    for line in page:
        if is_footer(line):
            continue
        for i, word in enumerate(line.words):
            value = expression(word.text)
            if not value:
                continue
            following = ' '.join(wd.text for wd in line.words[i + 1:])
            total = LINE_AMOUNT.search(following)
            if total or value[2] and UNIT.search(following):
                y = word.y + word.height / 2
                prices.append((y, word.x, *value))
                if total:
                    amounts.append((y, as_kopecks(total[1])))
                heights.append(word.height)
    if not heights:
        return [], '', None
    glyph = median(heights)
    footer = min((line.center for line in page if is_footer(line)
                  and line.center > min(p[0] for p in prices) + glyph), default=h)
    rows = [r for r in evidence_rows(prices, amounts, glyph) if r[0] < footer - glyph * .25]
    if not rows or len(rows) > 60:
        return [], '', None

    items, raw = [], []
    previous = 0
    for i, (y, x, price, qty, total, check) in enumerate(rows):
        top = max(0, round(y - glyph * 3.9 if i == 0 else previous + glyph * .39))
        bottom = min(h, round(y + glyph * .45))
        starts = []
        if folded:
            # The tax line belongs to the preceding item. Use the printed
            # index at the left, not the bounding box of a slanted full row.
            starts = [word.y for line in page if (word := line.words[0]).x < w * .15
                      and re.fullmatch(r'\d{1,3}[.)]?', word.text) and top < word.y < y]
            if len(starts) == 1:
                top = max(top, round(starts[0] - glyph * .65))
                if y - starts[0] < glyph:
                    bottom = min(h, round(y + glyph * .85))
        previous = y
        strip = flat.crop((0, top, w, bottom))
        if len(starts) == 1:
            ImageDraw.Draw(strip).rectangle((0, 0, w // 3, max(0, round(starts[0] - top - glyph * .12))), fill=255)
        # Hide the price and unit text on the anchor line, not the right end
        # of the preceding (potentially full-width) product name.
        margin = .63 if folded else .40
        ImageDraw.Draw(strip).rectangle((max(0, round(x - glyph * .14)), max(0, round(y - top - glyph * margin)),
                                         w, strip.height), fill=255)
        name_box = (round(w * .012), 0, round(w * (.96 if folded else .99)), strip.height)
        reading = scan(f'name-{i}', strip, name_box)
        name = clean_name(reading)
        traced, alternate, reconciled, reduced_size_read = [], [], [], []
        name_crop = ImageOps.expand(strip.crop(name_box), border=12, fill=255)
        traced_images = trace_name_lines(name_crop, glyph)
        for n, line_image in enumerate(traced_images):
            scaled = line_image.resize((line_image.width * 2, line_image.height * 2), Image.Resampling.BICUBIC)
            primary_line = scan(f'name-{i}-line-{n}', scaled, (0, 0, *scaled.size), mode='7')
            alternate_line = scan(f'name-{i}-alt-{n}', scaled, (0, 0, *scaled.size), mode='7', border=(22, 17, 22, 10))
            traced.extend(primary_line)
            alternate.extend(alternate_line)
            if len(traced_images) > 1 and len(primary_line) == 1:
                reduced = scaled.resize((round(scaled.width * .75), round(scaled.height * .75)), Image.Resampling.BICUBIC)
                extra = scan(f'name-{i}-wrap-{n}', reduced, (0, 0, *reduced.size), mode='7' if n == 0 else '13', border=(15,) * 4)
                reconciled.append(reconcile_words(primary_line[0], next(iter(alternate_line), None), next(iter(extra), None), known_word))
            else:
                reconciled.extend(primary_line)
                if len(traced_images) == 1 and not any(ocr_package_size(line.text) for line in (*primary_line, *alternate_line)):
                    # The reduced rendering can separate a short suffix (e.g. 1л)
                    # that looks like a word in the larger rendering.
                    reduced = scaled.resize((round(scaled.width * .6), round(scaled.height * .6)), Image.Resampling.BICUBIC)
                    reduced_size_read = scan(f'name-{i}-reduced', reduced, (0, 0, *reduced.size), mode='7', border=(15,) * 4)
        traced_name = clean_name(traced, known_word)
        alternate_name = clean_name(alternate, known_word)
        reduced_name = clean_name(reduced_size_read, known_word)
        references = (name, traced_name, alternate_name, reduced_name)
        size, size_check = preferred_size(*(ocr_package_size(text) for text in references))
        # Keep the original block reading if the traced lines lost substantial text.
        for candidate, source in ((clean_name(reconciled, known_word), reconciled), (alternate_name, alternate)):
            if candidate and len(candidate) >= len(name) * .70:
                # The balanced pass is less prone to clipping continuation lines;
                # on single lines prefer the tighter second read if sizes agree.
                if source is alternate and (len(traced) > 1 or size_check):
                    continue
                name, reading = candidate, source
        if size and ocr_package_size(name) != size and ocr_package_size(reduced_name) == size and len(reduced_name) >= len(name) * .70:
            name, reading = reduced_name, reduced_size_read
        if not name:
            continue
        unit_reads = ' '.join(line.text for line in page if abs(line.center - y) < glyph * .75)
        unit = 'кг' if re.search(r'\b(?:кг|kg)\b', unit_reads, re.I) else 'шт' if qty % 1 == 0 else ''
        # A conflicting size stays blank for review, but its printed token is
        # still not part of the product title.
        title = without_ocr_measure(name, ocr_package_size(name))
        read_titles = [without_ocr_measure(text, ocr_package_size(text)) for text in references]
        item = dict(name=sentence_case(proofread_name(title, read_titles, known_word)),
                    quantity=format(qty.normalize(), 'f'), unit=unit, unit_price=price, total=total,
                    category='Другое', package_size=size)
        if check:
            item['ocr_warning'] = 'Check the quantity and prices against the photo'
        if size_check:
            item['package_warning'] = 'Check the pack weight or volume against the photo'
        items.append(item)
        raw.extend(line.text for line in reading)
    # A washed-out ИТОГ label is common. Look for two occurrences separated
    # by a tax summary, or a separately verified payment after multiple rows.
    item_sum = sum(i['total'] for i in items)
    after_items = [line for line in page if line.center > rows[-1][0] + glyph]
    corroborated_total = None
    if len(items) == len(rows) and item_sum > 0 and not any(i.get('ocr_warning') for i in items):
        if len(items) >= 2 and confirmed_payment(after_items[:6], column_amounts, glyph, item_sum):
            corroborated_total = item_sum

        def contains_sum(line):
            match = LINE_AMOUNT.search(line.text.strip(' |—-'))
            return (match and as_kopecks(match[1]) == item_sum
                    or any(a == item_sum and abs(y - line.center) < glyph * .8 for y, a in amounts))

        for idx, line in enumerate(after_items):
            if re.search(r'\bсумма\s+н[дао]?с\b', fold(line.text)):
                before, after = after_items[max(0, idx - 2):idx], after_items[idx + 1:idx + 3]
                if all(any(map(contains_sum, side)) for side in (before, after)):
                    corroborated_total = item_sum
                    break
    return items, '\n'.join([*(line.text for line in page), '', *raw]), corroborated_total

"""Read the structured item table on Russian price / discount / quantity receipts."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
import csv
import re

from PIL import Image, ImageChops, ImageFilter, ImageOps

from package_measure import ocr_package_size, without_ocr_measure

AMOUNT = r'\d{1,8}[.,]\d{2}'
QTY = r'\d{1,5}(?:[.,]\d{1,3})?'
TABLE_HEADING = re.compile(r'\bцена\s+кол[-– ]?во\W+итого?\b', re.I)


@dataclass(frozen=True)
class Word:
    text: str
    x: int
    y: int
    width: int
    height: int

    @property
    def right(self):
        return self.x + self.width


@dataclass(frozen=True)
class Line:
    words: tuple

    @property
    def text(self):
        return ' '.join(word.text for word in self.words)

    @property
    def top(self):
        return min(word.y for word in self.words)

    @property
    def bottom(self):
        return max(word.y + word.height for word in self.words)

    @property
    def center(self):
        return (self.top + self.bottom) / 2


def read_lines(tsv, dx=0, dy=0, scale=1):
    lines = defaultdict(list)
    for row in csv.DictReader(tsv.splitlines(), delimiter='\t', quoting=csv.QUOTE_NONE):
        if row.get('level') != '5' or not row.get('text', '').strip():
            continue
        key = tuple(row[k] for k in ('page_num', 'block_num', 'par_num', 'line_num'))
        x, y, w, h = (round(int(row[k]) / scale) for k in ('left', 'top', 'width', 'height'))
        lines[key].append(Word(row['text'].strip(), x + dx, y + dy, w, h))
    return [Line(tuple(sorted(group, key=lambda word: word.x))) for group in lines.values()]


def fold(value):
    return value.lower().translate(str.maketrans('acehkopxynb', 'асенкорхулв'))


def header_geometry(lines):
    """Use header labels as anchors; don't assume a fixed photo crop or shop logo."""
    for line in sorted(lines, key=lambda row: row.top):
        prices = [w for w in line.words if fold(w.text).startswith('цена')]
        if len(prices) < 2:
            continue
        gross, net = prices[0], prices[-1]
        discount = next((w for w in reversed(line.words) if gross.x < w.x < net.x
                         and fold(w.text).startswith('скид')), None)
        qty = next((w for w in line.words if w.x >= net.right and fold(w.text).startswith('кол')), None)
        if discount and qty:
            last = next((w for w in line.words if w.x >= qty.right), None)
            return (gross, discount, net, qty, last)
    return None


def is_tax(line):
    # Include frequent glyph confusions in the НДС label, but require a tax rate.
    text = fold(line.text)
    return (re.match(r'^\W*н[даои]?с\s*[0-9]{1,3}(?:\s*%|\b)', text) is not None
            or re.match(r'^\W*[на][даои]?с\s+№', text) is not None and len(re.findall(AMOUNT, text)) >= 2)


def table_price_row(line):
    # A damaged rate and a fused multiplier ("НАС Zz, 119 11.9941") can
    # still locate a row. The separate cell reads determine its actual values.
    return is_tax(line) or re.match(r'^\W*н[даои]?с\s+\S+\s+\d+[.,]?\d*\s+\d+[.,]\d{3,4}$', fold(line.text))


def is_footer(line):
    return re.search(r'^\W*скидка\s+на\s+чек|^\W*итог(?:о)?(?:[\s:;=]|$)|наличными|безналичн|'
                     r'сумма\s+н[дао]с|место\s+расч[её]т|\b\d{2}[./]\d{2}[./]\d{2,4}\s+\d\d:\d\d',
                     fold(line.text)) is not None


def pair_rows(lines, header_bottom, footer_top, glyph, price_row=table_price_row):
    """Pair each tax/price row with nearby name rows directly above it."""
    awaiting, pairs = [], []
    for line in sorted(lines, key=lambda row: row.center):
        if not header_bottom < line.center < footer_top:
            continue
        if is_footer(line):
            break
        if price_row(line):
            names = []
            cursor = line.center
            for candidate in reversed(awaiting):
                if cursor - candidate.center > glyph * 1.65 or len(names) >= 3:
                    break
                names.append(candidate.text.strip(' |\\`~'))
                cursor = candidate.center
            # Keep tax rows without names as boundaries, even though we cannot use them.
            pairs.append((' '.join(reversed(names)), line))
            awaiting.clear()
        elif len(re.findall(AMOUNT, line.text)) >= 2 or re.search(r'\d+[.,]\d{2}[*×x]\d', line.text):
            # An unreadable tax label must not make its product a name fragment
            # of the following item.
            awaiting.clear()
        elif re.search(r'[a-zа-яё]{2}', line.text, re.I):
            awaiting.append(line)
    return pairs


def neighboring_size(lines, price_row, glyph):
    sizes = {tuple(size.items()) for line in lines
             if glyph * .48 < price_row.center - line.center < glyph * 1.65
             and not is_tax(line) and not is_footer(line)
             if (size := ocr_package_size(line.text)) is not None}
    return dict(next(iter(sizes))) if len(sizes) == 1 else None


def preferred_size(*reads):
    votes = Counter((s['amount'], s['unit']) for s in reads if s)
    strongest = votes.most_common()
    if not strongest:
        return None, False
    (amount, unit), count = strongest[0]
    if len(strongest) > 1 and count == strongest[1][1] or amount > 1000 and count == 1:
        # A stray digit often turns e.g. «300г» into «3009г». Larger sizes
        # are valid, but need corroboration before we use them for unit prices.
        return None, True
    return dict(amount=amount, unit=unit), False


def read_cells(run, gray, work, pairs, lanes, glyph):
    """Batch cropped cells into a single OCR invocation. Page IDs preserve empty cells."""
    cells = work / 'cells'
    cells.mkdir()
    paths = []
    for idx, (name, row) in enumerate(pairs):
        if not name:
            continue
        for field, (left, right) in lanes.items():
            if right - left < glyph / 3:
                continue
            for n, (shift, flavor) in enumerate(((0, 'gray'), (.1, 'sharp'), (-.07, 'binary'), (0, 'large'))):
                margin = glyph * .1
                top = max(0, round(row.top + shift * glyph - margin))
                bottom = min(gray.height, round(row.bottom + shift * glyph + margin))
                # Never pull pixels across a neighboring price row's midpoint.
                if idx:
                    top = max(top, round((row.center + pairs[idx - 1][1].center) / 2))
                if idx + 1 < len(pairs):
                    bottom = min(bottom, round((row.center + pairs[idx + 1][1].center) / 2))
                if bottom <= top:
                    continue
                snippet = ImageOps.autocontrast(gray.crop((left, top, right, bottom)), cutoff=1)
                if flavor == 'sharp':
                    snippet = snippet.filter(ImageFilter.UnsharpMask(radius=2, percent=180, threshold=3))
                elif flavor == 'binary':
                    snippet = snippet.point(lambda x: 255 if x > 155 else 0)
                elif flavor == 'large':
                    snippet = snippet.resize((snippet.width * 2, snippet.height * 2), Image.Resampling.BICUBIC)
                path = cells / f'{idx}-{field}-{n}.png'
                ImageOps.expand(snippet, border=max(6, round(glyph * .2)), fill=255).save(path)
                paths.append((path, idx, field))
    if not paths:
        return {}
    batch = work / 'cell-list.txt'
    batch.write_text(''.join(f'{path}\n' for path, _, _ in paths))
    tsv = run([str(batch), 'stdout', '-l', 'eng', '--psm', '7', '-c',
               'tessedit_char_whitelist=0123456789.,*x', 'tsv'])
    pages = defaultdict(list)
    for row in csv.DictReader(tsv.splitlines(), delimiter='\t', quoting=csv.QUOTE_NONE):
        if row.get('level') == '5' and row.get('text'):
            pages[int(row['page_num']) - 1].append(row['text'])
    values = defaultdict(lambda: defaultdict(list))
    for page, (_, idx, field) in enumerate(paths):
        values[idx][field].append(''.join(pages[page]))
    return values


def read_total_column(run, gray, work, pairs, lane, top, bottom, glyph):
    """Use a second pass with neighboring totals as context for difficult glyphs."""
    left, right = lane
    if right - left < glyph:
        return {}
    path = work / 'total-column.png'
    gray.crop((left, top, right, bottom)).save(path)
    tsv = run([str(path), 'stdout', '-l', 'eng', '--psm', '6', '-c',
               'tessedit_char_whitelist=0123456789.,*x', 'tsv'])
    result = defaultdict(list)
    for line in read_lines(tsv, left, top):
        value = line.text.replace(' ', '').strip('.,*x')
        if not re.fullmatch(AMOUNT, value):
            continue
        idx = min(range(len(pairs)), key=lambda i: abs(pairs[i][1].center - line.center))
        if abs(pairs[idx][1].center - line.center) <= glyph * .72:
            result[idx].append(value)
    return result


def as_kopecks(value):
    return int(Decimal(value.replace(',', '.')) * 100)


def repeated_price_table(text, total):
    """Recover a table with a damaged header but intact price × count rows."""
    if not total:
        return []
    header = re.search(r'(?im)скидка\s+цена\s+кол-во\s+итого\s*$', text)
    if not header:
        return []
    items = []
    name = ''
    for line in text[header.end():].splitlines():
        line = line.strip()
        if not line:
            continue
        if re.match(r'итог|наличными|безналичными', line, re.I):
            break
        if not name:
            name = line
            continue
        # A broken amount at the right edge is usable only if the pre-discount
        # price agrees with the net price AND the entire table balances.
        compact = re.sub(r'\s*([.,*])\s*', r'\1', line)
        match = re.search(fr'({AMOUNT})\*(\d{{1,4}})\s+(?:шт|wt|wr)\s+({AMOUNT})$', compact, re.I)
        if not match or not re.search('[а-яa-z]{2}', name, re.I):
            return []
        price, count, amount = as_kopecks(match[1]), int(match[2]), as_kopecks(match[3])
        if not price or not count:
            return []
        if price * count != amount:
            if compact[:match.start()].split()[-1:] != [match[1]]:
                return []
            amount = price * count
        if re.search(r'(?:\[[мm]\+?\]|\([мm]\))$', name, re.I):
            name = re.sub(r'\s*(?:\[[мm]\+?\]|\([мm]\))$', '', name, flags=re.I)
            name = re.sub(r'^\d{4}(?=[а-яa-z])', '', name, flags=re.I)
        name = re.sub(r'(?<=\d)r$', 'г', name, flags=re.I)
        size = ocr_package_size(name)
        name = without_ocr_measure(name, size)
        # The thermal print frequently merges Ж/М into Я/Н. Require both
        # the brand and mineral-water descriptor, not just a fuzzy prefix.
        if re.search(r'\bбор[жяи]о[мн]и\s+мин\s*\.\s*гидрокар\.?$', name, re.I):
            name = 'Вода боржоми'
        items.append(dict(name=name[:250], quantity=str(count), unit='шт', unit_price=price,
                          total=amount, package_size=size, category='Другое'))
        name = ''
    return items if not name and sum(i['total'] for i in items) == total else []


def single_tablet_item(gray, page, sparse, total, work, run):
    """Read a combination dose separately from the tightly spaced price row."""
    if not total or not (sale := re.search(r'(?im)^1\s+шт\.?\s*=\s*(\d+[.,]\d{2})\s*$', sparse)):
        return [], ''
    if as_kopecks(sale[1]) != total:
        return [], ''
    labels = [line for line in page if re.match(r'^[А-ЯЁа-яё-]+\s+ТАБЛ\.П\.[О0]\.', line.text, re.I)]
    if len(labels) != 1:
        return [], ''
    drug, form = labels[0].words[:2]
    x, y, h = drug.x, drug.y, drug.height
    left, right = form.right + round(h * .25), gray.width - round(h * 1.85)
    if right <= left or h < 10:
        return [], ''
    margin = round(.075 * h)
    path = work / 'dose.png'
    for angle in (0, 2.4, -2.4):
        rotated = gray.rotate(angle, center=(x, y), resample=Image.Resampling.BICUBIC, fillcolor=255)
        strip = rotated.crop((left, y - margin, right, y + h + margin))
        ImageOps.expand(strip, 15, 255).save(path)
        dose = run([str(path), 'stdout', '-l', 'rus', '--psm', '7', '-c',
                    'tessedit_char_whitelist=0123456789МГ+.,']).rstrip(' .,\n')
        # Trailing digits are the tablet count in a box, not purchased units.
        match = re.fullmatch(r'(\d{1,3})МГ\+(\d{1,3})МГ\d{0,3}', dose)
        if match:
            name = f'{drug.text.capitalize()}, таблетки, {match[1]}+{match[2]}мг'
            return [dict(name=name, quantity='1', unit='шт', unit_price=total, total=total,
                         package_size=None, category='Другое')], dose
    return [], ''


def numeric_item(values):
    """Return only arithmetic-consistent combinations; preserve uncertain rows as drafts."""
    units, amounts, quantities = Counter(), Counter(), Counter()
    for field, reads in values.items():
        for raw in reads:
            cleaned = raw.strip('.,x*').replace(' ', '')
            if field in ('unit', 'total') and re.fullmatch(AMOUNT, cleaned):
                (units if field == 'unit' else amounts)[as_kopecks(cleaned)] += 2
            elif field == 'unit_qty':
                matched = re.fullmatch(fr'({AMOUNT})([*x]?)({QTY})?', cleaned)
                if matched:
                    price, operator, qty = matched.groups()
                    units[as_kopecks(price)] += 2 if operator else 1
                    if qty and operator:
                        quantities[Decimal(qty.replace(',', '.'))] += 3
                    elif qty and len(qty) == 1:
                        quantities[Decimal(qty)] += 1
            elif field == 'qty' and re.fullmatch(QTY, cleaned):
                quantities[Decimal(cleaned.replace(',', '.'))] += 1

    def strongest(counter):
        candidates = counter.most_common(2)
        if candidates and candidates[0][1] >= 4 and (len(candidates) == 1 or candidates[0][1] > candidates[1][1]):
            return candidates[0][0]
        return None

    matches = []
    explicit = {q for q, votes in quantities.items() if q > 0 and votes >= 2}
    for price, price_votes in units.items():
        for total, total_votes in amounts.items():
            possible = explicit.copy()
            # If price and total are independently readable, a whole-number quantity
            # can be inferred. Never infer a fractional quantity from rounded money.
            if price > 0 and total > 0 and total % price == 0:
                q = Decimal(total // price)
                if q <= 100 and (not explicit or q in explicit or price_votes >= 4 and total_votes >= 4):
                    possible.add(q)
            for q in possible:
                delta = abs(price * q - total)
                if delta <= (1 if q != q.to_integral_value() else 0):
                    score = price_votes + total_votes + min(6, quantities[q])
                    matches.append((score, price, q, total))
    matches.sort(reverse=True)
    if matches and matches[0][0] >= 5 and (len(matches) == 1 or matches[0][0] > matches[1][0]):
        _, price, qty, total = matches[0]
        return price, format(qty.normalize(), 'f'), total, quantities[qty] < 2
    qty = strongest(quantities)
    price, total = strongest(units), strongest(amounts)
    if price is not None and total is not None:
        # Both lanes produced plausible but incompatible values. Don't assume
        # which lane was wrong merely to fill the draft fields.
        price = total = None
    return price, format(qty.normalize(), 'f') if qty else '', total, True


def table_bounds(gray, page, geometry):
    gross, discount, net, qty_header, last = geometry
    h = max(12, (gross.height + discount.height + net.height + qty_header.height) / 4)
    baseline = max(gross.y + gross.height, discount.y + discount.height, net.y + net.height, qty_header.y + qty_header.height)
    top = max(0, round(min(gross.y, net.y, qty_header.y) - .6 * h))
    bottom = min((line.top for line in page if line.top > baseline + h and is_footer(line)), default=gray.height)
    left = max(0, round(gross.x - 2 * h))
    names_right = min(gray.width, round(qty_header.right - 1.4 * h))
    return h, baseline, (left, top, names_right, bottom)


def net_expression(line, net_left):
    # Restrict the read to the net price and quantity. Never treat a repeated
    # pre-discount price as confirmation of the selling price.
    # A product's volume suffix (e.g. 0.751) can occupy the same lane.
    if not any(w.x < net_left and re.search(AMOUNT, w.text) for w in line.words):
        return None
    text = ''.join(w.text for w in line.words if w.x >= net_left).strip('.,‚_')
    match = re.fullmatch(fr'({AMOUNT})([*×xх%=]?)(\d{{1,4}})', text)
    if match:
        price, operator, qty = match.groups()
        price, qty = as_kopecks(price), int(qty)
        if qty and price:
            return price, qty, bool(operator)
    return None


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


def table_name(names, known_word):
    # Don't count the final digit of a split weight ("3 5г") as a separate pack.
    reads = [(name, ocr_package_size(name)) for name in names
             if not re.search(r'\d\s+\d+\s*(?:г|гр|мл|л|кг)$', name, re.I)]
    size, unsure = preferred_size(*(measure for _, measure in reads))
    titles = [without_ocr_measure(name, measure) for name, measure in reads if measure == size]
    if not titles:
        return names[0], size, True

    def score(title):
        return sum(len(word) for word in re.findall('[а-яё]{3,}', title.lower()) if known_word(word))

    title = max(titles, key=score).strip(' ‚,:<>')
    return proofread_name(title, names, known_word), size, unsure


def consensus_table(scans, net_left, glyph, total, known_word, unit_words=()):
    """One vote per scale and row. A missing operator can corroborate, not initiate, a read."""
    anchors = max(scans, key=len, default=[])
    if not total or not 1 <= len(anchors) <= 60:
        return []
    items = []
    for _, row in anchors:
        votes, explicit, names = Counter(), set(), []
        for scan in scans:
            nearby = [(name, other) for name, other in scan if abs(other.center - row.center) < glyph * .6]
            if len(nearby) != 1:
                continue
            name, other = nearby[0]
            expression = net_expression(other, net_left)
            if not expression:
                continue
            price, qty, operator = expression
            votes[price, qty] += 1
            if operator:
                explicit.add((price, qty))
            if name:
                names.append(re.sub(r'(?<=\d)r$', 'г', name, flags=re.I))
        best = votes.most_common(2)
        if not names or not best or best[0][1] < 2 or best[0][0] not in explicit:
            return []
        if len(best) > 1 and best[0][1] == best[1][1]:
            return []
        (price, qty), _ = best[0]
        name, size, unsure = table_name(names, known_word)
        unit = next((unit for y, unit in unit_words if abs(y - row.center) < glyph * .65), 'шт')
        item = dict(name=name[:250], quantity=str(qty), unit=unit,
                    unit_price=price, total=price * qty, category='Другое', package_size=size,
                    ocr_warning='Check the item name, unit and prices against the photo')
        if unsure:
            item['package_warning'] = 'Check the pack weight or volume against the photo'
        items.append(item)
    return items if sum(item['total'] for item in items) == total else []


def recover_table(gray, page, work, run, total, known_word):
    if not total:
        return [], ''
    geometry = header_geometry(page)
    if not geometry and any(TABLE_HEADING.search(fold(line.text)) for line in page):
        # A partial heading is a reason to retry segmentation, not enough to
        # guess column positions. Require the complete geometry on the retry.
        path = work / 'table-page.png'
        gray.save(path)
        page = read_lines(run([str(path), 'stdout', '-l', 'rus', '--psm', '6', 'tsv']))
        geometry = header_geometry(page)
        if geometry:
            items, text = layout_items(gray, page, work, run)
            amounts = [item['total'] for item in items]
            if amounts and None not in amounts and sum(amounts) == total:
                return items, text
    if not geometry:
        return [], ''
    h, baseline, (_, top, right, bottom) = table_bounds(gray, page, geometry)
    glyph = round(h)
    left = max(0, geometry[0].x - 2 * glyph)
    net_left = geometry[2].x - 3 * glyph
    if right <= left or bottom <= top:
        return [], ''
    # Subtract local illumination, padding the filter so the edge of the
    # column doesn't change the contrast of clipped characters.
    radius = round(glyph * .42)
    strip = gray.crop((left - radius, top - radius, right + radius, bottom + radius))
    background = strip.filter(ImageFilter.BoxBlur(radius))
    strip = ImageChops.subtract(strip, background, scale=.28, offset=255)
    strip = ImageOps.crop(strip, radius)
    path = work / 'contrast-table.png'
    scans, raw = [], []
    for scale, language in ((.75, 'rus+eng'), (.7, 'rus'), (.625, 'rus'), (1, 'rus')):
        strip.resize((round(strip.width * scale), round(strip.height * scale))).save(path)
        lines = read_lines(run([str(path), 'stdout', '-l', language, '--psm', '6', 'tsv']), left, top, scale)
        # Price rows span both columns and often have taller boxes than the header.
        scans.append(pair_rows(lines, baseline, bottom, glyph * 1.25, lambda line: net_expression(line, net_left)))
        raw.append('\n'.join(line.text for line in lines))
    # The cropped expression ends before the selling unit. Use the full page
    # for explicit units instead of assuming that integer quantities are pieces.
    unit_x = geometry[3].right
    units = [(word.y + word.height / 2, unit) for line in page for word in line.words
             if unit_x - glyph / 3 <= word.x < unit_x + 1.4 * glyph
             and (unit := fold(word.text).strip('.,')) in ('кг', 'шт', 'г', 'л', 'мл')]
    return consensus_table(scans, net_left, glyph, total, known_word, units), '\n\n'.join(raw)


def layout_items(gray, page, work, run):
    geometry = header_geometry(page)
    if not geometry:
        return [], ''
    gross, discount, net, qty_header, last = geometry
    h, baseline, (left, top, names_right, bottom) = table_bounds(gray, page, geometry)
    if names_right <= left or bottom <= top:
        return [], ''
    name_crop = work / 'name-column.png'
    strip = gray.crop((left, top, names_right, bottom))
    strip.save(name_crop)
    name_page = read_lines(run([str(name_crop), 'stdout', '-l', 'rus+eng', '--psm', '6', 'tsv']), left, top)
    pairs = pair_rows(name_page, baseline, bottom, h)
    if not pairs or len(pairs) > 60:
        return [], ''

    # A reduced-scale pass often reads small package suffixes (e.g. «0.75Л»)
    # better. Join by price-row height, not by product-name spelling or index.
    alternate_crop = work / 'name-column-reduced.png'
    scale = .85
    strip.resize((round(strip.width * scale), round(strip.height * scale)), Image.Resampling.BICUBIC).save(alternate_crop)
    alternate_page = read_lines(run([str(alternate_crop), 'stdout', '-l', 'rus+eng', '--psm', '6', 'tsv']), left, top, scale)
    alternate_pairs = pair_rows(alternate_page, baseline, bottom, h)
    full_reduced = work / 'full-reduced.png'
    width = min(gray.width, 1200)
    full_scale = width / gray.width
    gray.resize((width, round(gray.height * full_scale)), Image.Resampling.BICUBIC).save(full_reduced)
    full_page = read_lines(run([str(full_reduced), 'stdout', '-l', 'rus+eng', '--psm', '6', 'tsv']), scale=full_scale)

    def lane(x1, x2):
        return max(0, min(gray.width, round(x1))), max(0, min(gray.width, round(x2)))

    right_edge = max(qty_header.right + 4 * h, last.right + .6 * h if last else gray.width)
    lanes = dict(unit=lane(net.x - 1.65 * h, qty_header.x - .55 * h),
                 qty=lane(qty_header.x - .48 * h, qty_header.x + .76 * h),
                 unit_qty=lane(net.x - 1.65 * h, qty_header.x + h),
                 total=lane(qty_header.right + 1.4 * h, right_edge))
    cells = read_cells(run, gray, work, pairs, lanes, h)
    column = read_total_column(run, gray, work, pairs, lanes['total'], top, bottom, h)
    result = []
    for idx, (name, row) in enumerate(pairs):
        if not name:
            continue
        observed = cells.get(idx, defaultdict(list))
        observed['total'].extend(column.get(idx, []))
        unit_price, quantity, total, check = numeric_item(observed)
        unit_words = [fold(w.text).strip('.,') for line in page for w in line.words
                      if qty_header.right - h / 3 <= w.x < lanes['total'][0]
                      and abs(w.y + w.height / 2 - row.center) < h * .65]
        unit = 'кг' if 'кг' in unit_words else 'шт' if not quantity or Decimal(quantity) % 1 == 0 else ''
        item = dict(name=name[:250], quantity=quantity, unit=unit, unit_price=unit_price, total=total, category='Другое')
        first_size = ocr_package_size(name)
        alt_name, alt_row = min(alternate_pairs, key=lambda pair: abs(pair[1].center - row.center), default=('', row))
        alt_size = ocr_package_size(alt_name) if abs(alt_row.center - row.center) < h * .55 else None
        item['package_size'], size_check = preferred_size(first_size, alt_size, neighboring_size(full_page, row, h))
        item['name'] = without_ocr_measure(item['name'], first_size)
        if size_check:
            item['package_warning'] = 'Check the pack weight or volume against the photo'
        if check or not unit:
            item['ocr_warning'] = 'Check the quantity and prices against the photo'
        result.append(item)
    return result, '\n'.join(line.text for line in name_page)

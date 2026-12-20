"""Read quantity-first receipts with expressions and totals at opposite margins."""

from collections import Counter
from decimal import Decimal
from statistics import median
import re

from PIL import Image, ImageChops, ImageFilter, ImageOps

from package_measure import ocr_package_size, without_ocr_measure
from receipt_blocks import SKU, clean_name, proofread_name, sentence_case, trace_name_lines
from receipt_layout import AMOUNT, QTY, as_kopecks, read_lines


LEFT = re.compile(fr'({QTY})[*×xх]({AMOUNT})[.=]*', re.I)
# A fiscal tax-class letter is sometimes read as a trailing digit (Б → 6).
RIGHT = re.compile(fr'=?({AMOUNT})[АБВГДЕAB658]?', re.I)
COUNT = re.compile(r'(?im)^\s*позици[йия]\s*[:=]?\s*(\d{1,4})\s*$')


def split_values(expressions, amounts, glyph, expected_total=None, expected_count=None):
    groups = []
    for row in sorted(expressions):
        if groups and row[0] - groups[-1][0][0] <= glyph * .65:
            groups[-1].append(row)
        else:
            groups.append([row])
    if not 2 <= len(groups) <= 60 or expected_count is not None and len(groups) != expected_count:
        return []

    result = []
    for group in groups:
        y = median(row[0] for row in group)
        quantity_votes = Counter(qty for _, qty, _ in group).most_common()
        qty, votes = quantity_votes[0]
        if qty <= 0 or len(quantity_votes) > 1 and votes == quantity_votes[1][1]:
            return []
        prices = {price for _, q, price in group if q == qty and price > 0}
        nearby = Counter(total for at, total in amounts if total > 0 and abs(at - y) < glyph * 1.25)
        matched = []
        for total, reads in nearby.items():
            exact = [price for price in prices if abs(qty * price - total) <= (1 if qty % 1 else 0)]
            if len(exact) == 1:
                matched.append((reads, exact[0], total, False))
            elif not exact and qty == 1 and reads >= 2 and expected_total is not None and expected_count is not None:
                # Permit one OCR digit mismatch only with two amount readings,
                # explicit Qty=1, and independently printed count and total.
                if any(len(str(p)) == len(str(total)) and sum(a != b for a, b in zip(str(p), str(total))) == 1 for p in prices):
                    matched.append((reads, total, total, True))
        matched.sort(key=lambda row: (not row[3], row[0]), reverse=True)
        if not matched or len(matched) > 1 and (matched[0][3], matched[0][0]) == (matched[1][3], matched[1][0]):
            return []
        _, price, total, warning = matched[0]
        result.append((y, qty, price, total, warning))
    return result if expected_total is None or sum(v[3] for v in result) == expected_total else []


def split_column_items(gray, work, run, known_word, receipt_text, expected_total):
    gray = gray.copy()
    gray.thumbnail((1550, 3900))
    w, h = gray.size
    if w < 200 or h < 300:
        return [], ''
    counts = {int(m) for m in COUNT.findall(receipt_text) if 2 <= int(m) <= 60}
    if len(counts) > 1:
        return [], ''
    count = next(iter(counts), None)
    background = gray.resize((w // 8, h // 8)).filter(ImageFilter.GaussianBlur(6))
    normalized = ImageChops.subtract(gray, background.resize(gray.size, Image.Resampling.BICUBIC), offset=230)
    normalized = normalized.point(lambda v: min(255, max(0, (v - 118) * 3)))

    def scan(name, image, box, numeric=False, mode='6', border=18):
        path = work / f'split-{name}.png'
        ImageOps.expand(image.crop(box), border=border, fill=255).save(path)
        extra = ['-c', 'tessedit_char_whitelist=0123456789.,*='] if numeric else []
        tsv = run([str(path), 'stdout', '-l', 'eng' if numeric else 'rus+eng', '--psm', mode, *extra, 'tsv'])
        return read_lines(tsv, box[0] - border, box[1] - border)

    expressions, amounts, heights = [], [], []
    for name, image, top, bottom, left, inner, outer in (
            ('gray', gray, .10, .69, .015, .365, .985),
            ('contrast', normalized, .10, .69, .015, .365, .985),
            ('wide', gray, .04, .94, .022, .38, .98)):
        y1, y2 = round(h * top), round(h * bottom)
        for line in scan(f'{name}-quantity', image, (round(w * left), y1, round(w * inner), y2), True):
            if match := LEFT.fullmatch(line.text.replace(' ', '').rstrip('.,')):
                expressions.append((line.center, Decimal(match[1].replace(',', '.')), as_kopecks(match[2])))
                heights.append(median(word.height for word in line.words))
        for line in scan(f'{name}-amount', image, (round(w * .8), y1, round(w * outer), y2), True):
            if match := RIGHT.fullmatch(line.text.replace(' ', '').rstrip('.,')):
                amounts.append((line.center, as_kopecks(match[1])))
    if not heights:
        return [], ''
    glyph = median(heights)
    rows = split_values(expressions, amounts, glyph, expected_total, count)
    if not rows:
        return [], ''

    items, raw = [], []
    previous = None
    for i, (y, qty, price, total, warning) in enumerate(rows):
        top = max(0, round(previous + glyph * .48 if previous is not None else y - glyph * 3.2))
        bottom = min(h, round(y + glyph * .54))
        previous = y
        strip = normalized.crop((round(w * .01), top, round(w * .987), bottom))
        names = []
        for j, band in enumerate(trace_name_lines(strip, glyph)):
            reads = scan(f'{i}-name-{j}', band, (0, 0, *band.size), mode='7')
            if not reads or LEFT.match(reads[0].text.replace(' ', '')):
                continue
            text = clean_name(reads, known_word)
            if not text:
                continue
            if not SKU.match(text):
                names.append((False, text))
                continue
            scaled = band.resize((band.width * 2, band.height * 2), Image.Resampling.BICUBIC)
            variants = [text]
            for label, image, mode, border in (('large', scaled, '7', 36), ('raw', band, '13', 18)):
                alternate = clean_name(scan(f'{i}-{label}-{j}', image, (0, 0, *image.size), mode=mode, border=border), known_word)
                if SKU.match(alternate):
                    variants.append(alternate)
            variants = [SKU.sub('', v).strip(' .,-') for v in variants]

            def quality(value):
                words = re.findall(r'(?<!\w)[а-яё]{3,}(?!\w)', value.lower())
                return (sum(len(word) for word in words if known_word and known_word(word)), bool(ocr_package_size(value)))

            best = max(variants, key=quality)
            names.append((True, proofread_name(best, variants, known_word)))
        # A long numeric prefix is a product code, useful for finding the start
        # of the name even if a header overlapped the first product line.
        starts = [k for k, (has_sku, _) in enumerate(names) if has_sku]
        if len(starts) == 1:
            names = names[starts[0]:]
        name = ' '.join(n for _, n in names if re.search(r'[a-zа-яё]{3,}', n, re.I))[:250]
        if not name:
            return [], ''
        size = ocr_package_size(name)
        item = dict(name=sentence_case(without_ocr_measure(name, size)), package_size=size,
                    quantity=format(qty.normalize(), 'f'), unit='шт' if qty % 1 == 0 else '',
                    unit_price=price, total=total, category='Другое')
        if warning:
            item['ocr_warning'] = 'Check the quantity and prices against the photo'
        items.append(item)
        raw.append(name)
    return items, '\n'.join(raw)

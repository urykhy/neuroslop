"""Per-shop OCR correction suggestions, backed only by reviewed receipt items."""

from collections import defaultdict
from difflib import SequenceMatcher
import re
import unicodedata
from uuid import uuid4

from package_measure import ocr_package_size, without_ocr_measure


def key(text):
    # Keep punctuation and digits: a decimal point or size can identify a product.
    text = unicodedata.normalize('NFKC', text).casefold().replace('ё', 'е')
    return ' '.join(text.split())


MARKERS = re.compile(r'(\d+(?:[.,]\d+)*)\s*(%|(?:кг|мл|мг|шт|г|л|kg|ml|mg|g|l)(?![^\W\d_]))?')


def numeric_markers(source):
    return tuple((number.replace(',', '.'), unit) for number, unit in MARKERS.findall(source))


def product_spelling(source):
    # Thermal printers use dots both between words and inside abbreviations.
    # Compare spelling only after checking numeric markers independently.
    return re.sub(r'[\s.,№]+', '', source).translate(str.maketrans('acenkopx', 'асепкорх'))


def add_origins(items):
    return [dict(item, ocr_id=uuid4().hex, ocr_name=item['name'], ocr_category=item['category'])
            if not item.get('ocr_id') else item for item in items]


def record_review(db, receipt_id, shop, items):
    db.execute('DELETE FROM correction_example WHERE receipt_id=?', (receipt_id,))
    db.executemany('INSERT INTO correction_example VALUES (?,?,?,?,?,?,?)', [
        (receipt_id, item['ocr_id'], key(shop), key(item['ocr_name']), item['name'], item['category'],
         int(item['name'] != item['ocr_name'] or item['category'] != item['ocr_category']))
        for item in items if item.get('ocr_id') and key(item['ocr_name'])
    ])


def suggestions(db, receipt):
    if receipt['status'] != 'review' or not receipt['shop']:
        return {}
    examples = defaultdict(dict)
    for source, name, category, corrected in db.execute('''
        SELECT source_key, name, category, max(corrected) FROM correction_example
        WHERE shop_key=? AND receipt_id<>? GROUP BY source_key, name, category
    ''', (key(receipt['shop']), receipt['id'])):
        examples[source][(name, category)] = bool(corrected)
    by_markers = defaultdict(list)
    by_pack = defaultdict(list)
    for source in examples:
        by_markers[numeric_markers(source)].append(source)
        # Older drafts still included the package in the OCR title.
        if size := ocr_package_size(source):
            title = without_ocr_measure(source, size)
            by_pack[size['amount'], size['unit'], numeric_markers(title)].append((source, title))

    def match(source, size):
        if source in examples:
            # A conflicting exact match should never fall through to a fuzzy guess.
            choices = examples[source]
            return (next(iter(choices)), 'exact') if len(choices) == 1 and any(choices.values()) else None
        if len(source) < 10:
            return None
        matches = {}
        markers = numeric_markers(source)
        candidates = [(s, s) for s in by_markers[markers]]
        if size:
            candidates.extend(by_pack[size['amount'], size['unit'], markers])
        spelling = product_spelling(source)
        for example, title in candidates:
            if len(title) < 10:
                continue
            other = product_spelling(title)
            if abs(len(spelling) - len(other)) > max(len(spelling), len(other)) * .2:
                continue
            score = SequenceMatcher(None, spelling, other, autojunk=False).ratio()
            if score < .88:
                continue
            for target, corrected in examples[example].items():
                # Even an unchanged review can block an ambiguous fuzzy match.
                best, supported = matches.get(target, (0, False))
                matches[target] = (max(best, score), supported or corrected)
        ranked = sorted(matches.items(), key=lambda entry: entry[1][0], reverse=True)
        if not ranked or not ranked[0][1][1] or len(ranked) > 1 and ranked[0][1][0] - ranked[1][1][0] < .05:
            return None
        return ranked[0][0], 'similar'

    result = {}
    for item in receipt['items']:
        if not item.get('ocr_id'):
            continue
        candidate = match(key(item['ocr_name']), item.get('package_size'))
        if candidate:
            (name, category), kind = candidate
            if name != item['name'] or category != item['category']:
                result[item['ocr_id']] = dict(name=name, category=category, kind=kind)
    return result

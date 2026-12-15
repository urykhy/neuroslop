"""Per-shop OCR correction suggestions, backed only by reviewed receipt items."""

from collections import defaultdict
from difflib import SequenceMatcher
import re
import unicodedata
from uuid import uuid4


def key(text):
    # Keep punctuation and digits: a decimal point or size can identify a product.
    text = unicodedata.normalize('NFKC', text).casefold().replace('ё', 'е')
    return ' '.join(text.split())


MARKERS = re.compile(r'(\d+(?:[.,]\d+)*)\s*(%|(?:кг|мл|мг|шт|г|л|kg|ml|mg|g|l)(?![^\W\d_]))?')


def numeric_markers(source):
    return tuple((number.replace(',', '.'), unit) for number, unit in MARKERS.findall(source))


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
    for source in examples:
        by_markers[numeric_markers(source)].append(source)

    def match(source):
        if source in examples:
            # A conflicting exact match should never fall through to a fuzzy guess.
            choices = examples[source]
            return (next(iter(choices)), 'exact') if len(choices) == 1 and any(choices.values()) else None
        if len(source) < 10:
            return None
        matches = {}
        for example in by_markers[numeric_markers(source)]:
            if len(example) < 10 or abs(len(source) - len(example)) > max(len(source), len(example)) * .2:
                continue
            score = SequenceMatcher(None, source, example, autojunk=False).ratio()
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
        candidate = match(key(item['ocr_name']))
        if candidate:
            (name, category), kind = candidate
            if name != item['name'] or category != item['category']:
                result[item['ocr_id']] = dict(name=name, category=category, kind=kind)
    return result

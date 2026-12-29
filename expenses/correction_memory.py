"""Per-shop OCR correction suggestions, backed only by reviewed receipt items."""

from collections import defaultdict
from difflib import SequenceMatcher
import json
import re
from statistics import median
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


LOOKALIKES = str.maketrans('abcenkoptx', 'авсепкортх')


def product_words(text):
    # Normalize lookalikes only for comparison, never in the suggested title.
    return tuple(re.findall(r'[^\W_]+', text.translate(LOOKALIKES)))


def strip_code(text):
    # Four-character stock codes can run into the brand or include a misread
    # digit. Keep standalone numbers, units, percentages and model suffixes.
    return re.sub(r'^(?:\d{4}(?=[а-яa-z]{3})|[a-zа-я]\d{3}[a-zа-я](?=\s))', '', text).strip()


def known_product_score(source, approved, alias, packed):
    """Compare a new read with an approved title, not just the old printer text."""
    if numeric_markers(source) != numeric_markers(approved):
        return 0
    words, title = product_words(source), product_words(approved)
    spelling = ''.join(title)
    if len(spelling) < 7:
        return 0
    # A printer can add a brand prefix and abbreviated description around
    # the complete product name. Only allow containment with a matching pack.
    if packed and any(words[i:i + len(title)] == title for i in range(len(words) - len(title) + 1)):
        # A single common noun is not enough to discard a flavor or variety.
        context = (set(words) & set(product_words(alias))) - set(title)
        if len(title) > 1 or any(len(w) >= 3 for w in context):
            return .95
    observed = ''.join(words)
    if abs(len(observed) - len(spelling)) > max(len(observed), len(spelling)) * .2:
        return 0
    score = SequenceMatcher(None, observed, spelling, autojunk=False).ratio()
    return score if score >= .9 else 0


def packed_alias_score(source, alias):
    # Permit a noisier historical OCR match only with two distinct shared
    # words. A common pack, price or flavor alone doesn't identify a product.
    if numeric_markers(source) != numeric_markers(alias):
        return 0
    words, other = product_words(source), product_words(alias)
    if len({word for word in set(words) & set(other) if len(word) >= 3 and word.isalpha()}) < 2:
        return 0
    score = SequenceMatcher(None, ''.join(words), ''.join(other), autojunk=False).ratio()
    return score if score >= .84 else 0


def product_context(item):
    size = item.get('package_size') or ocr_package_size(item['ocr_name'])
    return item['unit'], (size['amount'], size['unit']) if size else None


def alias_score(source, alias):
    if min(len(source), len(alias)) < 10 or numeric_markers(source) != numeric_markers(alias):
        return 0
    spelling, other = product_spelling(source), product_spelling(alias)
    if abs(len(spelling) - len(other)) > max(len(spelling), len(other)) * .2:
        return 0
    score = SequenceMatcher(None, spelling, other, autojunk=False).ratio()
    return score if score >= .88 else 0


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


def learn_letters(observations, rid, source, title):
    # A renamed product isn't a transcription. Only learn a single differing
    # letter in otherwise aligned words, never digits or arbitrary expansions.
    before, after = product_words(source), product_words(title)
    if len(before) != len(after) or numeric_markers(source) != numeric_markers(title):
        return
    for left, right in zip(before, after):
        if len(left) != len(right) or len(left) < 4 or not left.isalpha() or not right.isalpha():
            continue
        edits = [(a, b) for a, b in zip(left, right) if a != b]
        if len(edits) == 1:
            a, b = edits[0]
            observations[a][b].add(rid)


def learned_score(source, title, letters):
    if not letters or numeric_markers(source) != numeric_markers(title):
        return 0
    before, after = product_words(source), product_words(title)
    if tuple(map(len, before)) != tuple(map(len, after)):
        return 0
    text = ''.join(before)
    edits = [(a, b) for a, b in zip(text, ''.join(after)) if a != b]
    if len(text) >= 5 and 1 <= len(edits) <= min(2, len(text) // 5) and all(letters.get(a) == b for a, b in edits):
        return .9
    return 0


def evidence(item, kind, similarity, prices, repeats):
    """Explain a match without changing a financial field. Scores are not probabilities."""
    recent = [p for p in prices.values() if p and p > 0][:12]
    typical = round(median(recent)) if recent else None
    price = item.get('unit_price')
    compatible = bool(typical and price and typical * .65 <= price <= typical * 1.35)
    unusual = bool(len(recent) >= 2 and price is not None and (price > typical * 2 or price * 2 < typical))
    score = round(80 * similarity) + min(9, 3 * len(prices)) + (5 if compatible else 0)
    if product_context(item)[1]:
        score += 5
    # Distinct receipts must support the exact print, not just the product.
    if (kind != 'exact' or repeats < 2 or not compatible or len(key(item['ocr_name'])) < 6
            or item.get('ocr_warning') or item.get('package_warning')):
        score = min(score, 94)
    return dict(confidence=score, reviews=len(prices), prefill=score >= 95,
                unusual_price=unusual, typical_price=typical)


def recognition(db, receipt):
    if receipt['status'] != 'review' or not receipt['shop']:
        return {}, {}
    examples = defaultdict(dict)
    products = defaultdict(dict)
    history = defaultdict(dict)
    repeats = defaultdict(set)
    observations = defaultdict(lambda: defaultdict(set))
    contexts = {product_context(item) for item in receipt['items'] if item.get('ocr_id')}
    if not contexts:
        return {}, {}
    # Read each reviewed receipt once. The item holds the current selling unit
    # and pack, including edits made by a subsequent product merge.
    for rid, items in db.execute('''
        SELECT id, items FROM receipt WHERE status='approved' AND id IN (
            SELECT receipt_id FROM correction_example WHERE shop_key=? AND receipt_id<>?
        ) ORDER BY purchased DESC, id
    ''', (key(receipt['shop']), receipt['id'])):
        for item in json.loads(items):
            if not item.get('ocr_id') or not (source := key(item['ocr_name'])):
                continue
            target = item['name'], item['category']
            corrected = target != (item['ocr_name'], item['ocr_category'])
            examples[source][target] = corrected or examples[source].get(target, False)
            learn_letters(observations, rid, source, key(item['name']))
            context = product_context(item)
            if context not in contexts:
                continue
            # Older drafts still included the package in the OCR title.
            size = item.get('package_size') or ocr_package_size(source)
            alias = without_ocr_measure(source, size)
            title = key(without_ocr_measure(target[0], size))
            products[context][source, target] = alias, title
            history[context, key(target[0]), target[1]].setdefault(rid, item.get('unit_price'))
            repeats[context, source, target].add(rid)

    letters = {a: b for a, choices in observations.items() if len(choices) == 1
               for b, receipts in choices.items() if len(receipts) >= 2}

    def match(item):
        source = key(item['ocr_name'])
        goods = products[product_context(item)]
        if source in examples:
            # A conflicting exact match should never fall through to a fuzzy guess.
            choices = examples[source]
            if len(choices) == 1:
                target = next(iter(choices))
                if (source, target) in goods:
                    return target, 'exact', 1
            return None
        matches = {}
        size = item.get('package_size') or ocr_package_size(source)
        source = without_ocr_measure(source, size)
        probe = strip_code(source) if size else source
        for (original, target), (alias, title) in goods.items():
            old_score = alias_score(source, alias)
            score = max(known_product_score(probe, title, alias, bool(size)), learned_score(probe, title, letters))
            if size:
                score = max(score, packed_alias_score(probe, strip_code(alias)))
            if not (old_score or score):
                continue
            # Casing variants are one product, but competing categories or
            # different approved names must still be able to veto a guess.
            identity = key(target[0]), target[1]
            best, supported, display = matches.get(identity, (0, False, target))
            trusted = len(examples[original]) == 1 and (score > 0 or examples[original][target])
            matches[identity] = max(best, old_score, score), supported or trusted, display
        ranked = sorted(matches.values(), key=lambda entry: entry[0], reverse=True)
        if not ranked or not ranked[0][1] or len(ranked) > 1 and ranked[0][0] - ranked[1][0] < .05:
            return None
        return ranked[0][2], 'similar', ranked[0][0]

    result, details = {}, {}
    for item in receipt['items']:
        if not item.get('ocr_id'):
            continue
        candidate = match(item)
        if candidate:
            target, kind, score = candidate
            name, category = target
            context, source = product_context(item), key(item['ocr_name'])
            profile = evidence(item, kind, score, history[context, key(name), category],
                               len(repeats[context, source, target]))
            changed = name != item['name'] or category != item['category']
            if changed and (kind != 'exact' or examples[source][target]):
                result[item['ocr_id']] = dict(name=name, category=category, kind=kind)
            if item['ocr_id'] in result or profile['unusual_price']:
                details[item['ocr_id']] = profile
    return result, details


def suggestions(db, receipt):
    return recognition(db, receipt)[0]

"""Read package mass/volume without confusing it with receipt quantity."""

from decimal import Decimal
import re


UNITS = {'г': ('г', 1), 'гр': ('г', 1), 'g': ('г', 1), 'кг': ('г', 1000), 'kg': ('г', 1000),
         'мл': ('мл', 1), 'ml': ('мл', 1), 'мl': ('мл', 1), 'mл': ('мл', 1),
         'л': ('мл', 1000), 'l': ('мл', 1000)}
MEASURE = re.compile(r'(?<!\d)(?<!\d[.,])([0-9]{1,5}(?:[.,]\s*\d{1,3})?)\s*('
                     + '|'.join(sorted(UNITS, key=len, reverse=True)) + r')(?!\w)', re.I)
OCR_ZERO = re.compile(r'(?<![\w.,])([0-9][0-9оo]{0,4})\s*(?=(?:'
                      + '|'.join(sorted(UNITS, key=len, reverse=True)) + r')(?!\w))', re.I)


def package_size(text):
    sizes = set()
    for match in MEASURE.finditer(text):
        # A multipack such as «6×250 мл» is not a single 250 ml package.
        # Leave it unresolved rather than computing a misleading unit price.
        if (re.search(r'\d\s*[xх×*]\s*$', text[:match.start()], re.I)
                or re.match(r'^\s*[xх×*]\s*\d', text[match.end():], re.I)):
            return None
        number, raw_unit = match.groups()
        unit, multiplier = UNITS[raw_unit.lower()]
        amount = Decimal(re.sub(r'\s+', '', number).replace(',', '.')) * multiplier
        if amount == amount.to_integral_value() and 0 < amount <= 100_000:
            sizes.add((int(amount), unit))
    if len(sizes) == 1:
        amount, unit = sizes.pop()
        return dict(amount=amount, unit=unit)
    return None


def normalize_ocr_measure(text):
    # Only read O as zero inside a digit-led token immediately before a known
    # unit. Do not turn a standalone letter or a brand into a measurement.
    return OCR_ZERO.sub(lambda m: re.sub('[оo]', '0', m[1], flags=re.I) + m[0][len(m[1]):], text)


def ocr_package_size(text):
    return package_size(normalize_ocr_measure(text))


def without_ocr_measure(text, size):
    """Remove a recognized pack measurement from the title, not from raw OCR."""
    if not size:
        return text
    normalized = normalize_ocr_measure(text)
    if package_size(normalized) != size:
        return text
    for match in reversed(list(MEASURE.finditer(normalized))):
        if package_size(match[0]) == size:
            text = text[:match.start()] + text[match.end():]
    return re.sub(r'\s{2,}', ' ', text).strip(' .,-;') or normalized


def validate_size(value):
    if value is None:
        return None
    if (not isinstance(value, dict) or type(value.get('amount')) is not int
            or not 1 <= value['amount'] <= 100_000 or value.get('unit') not in ('г', 'мл')):
        raise ValueError('Enter the pack size in grams or millilitres')
    return dict(amount=value['amount'], unit=value['unit'])

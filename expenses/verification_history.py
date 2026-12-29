"""Server-side OCR baselines and verified field changes, independent of suggestions."""

from decimal import Decimal, InvalidOperation
import json
from collections import Counter, defaultdict

from package_measure import package_size


# Bump when changing how a photo is recognized, not when changing review suggestions.
OCR_VERSION = '1'
RECEIPT_FIELDS = ('shop', 'purchased', 'total')
ITEM_FIELDS = ('name', 'category', 'quantity', 'unit', 'package_size', 'unit_price', 'total')


def capture(db, rid, original, raw, version=OCR_VERSION):
    db.execute('INSERT INTO ocr_run(receipt_id, version, original, raw) VALUES (?, ?, ?, ?)',
               (rid, version, json.dumps(original, ensure_ascii=False), raw))


def same_value(field, before, after):
    if field == 'quantity':
        # A browser edit can turn 1.000 into 1. An unreadable quantity, on
        # the other hand, is a real correction even when the reviewer enters 1.
        try:
            return Decimal(str(before)) == Decimal(str(after))
        except InvalidOperation:
            pass
    return before == after


def field_changes(original, verified, fields):
    return {field: {'before': original.get(field), 'after': verified.get(field)}
            for field in fields if not same_value(field, original.get(field), verified.get(field))}


def compare(original, verified):
    """Use validated OCR identities, never product names or mutable row positions."""
    remaining = {item['ocr_id']: item for item in original['items']}
    changed, added = {}, []
    for item in verified['items']:
        item_id = item.get('ocr_id')
        if not item_id:
            added.append({field: item.get(field) for field in ITEM_FIELDS})
            continue
        before = remaining.pop(item_id)
        if 'package_size' not in before:
            # Match the package shown by Store.public for older drafts.
            before = dict(before, package_size=package_size(before['name']))
        differences = field_changes(before, item, ITEM_FIELDS)
        if differences:
            changed[item_id] = differences
    return dict(receipt=field_changes(original, verified, RECEIPT_FIELDS), items=changed,
                added=added, removed=list(remaining))


def record_verification(db, rid, verified, offers=None):
    run = db.execute('SELECT id, original FROM ocr_run WHERE receipt_id=? ORDER BY id DESC LIMIT 1',
                     (rid,)).fetchone()
    if not run:
        # Previously approved receipts do not contain the original OCR amounts.
        return
    run_id, original = run
    comparison = compare(json.loads(original), verified)
    previous = db.execute('SELECT changes FROM ocr_verification WHERE run_id=? ORDER BY id DESC LIMIT 1',
                          (run_id,)).fetchone()
    # Keep the actual suggestions from the first review. Reopening an approved
    # receipt must not evaluate it against a history containing itself.
    if previous:
        offers = json.loads(previous[0]).get('offers')
    if offers:
        retained = {i.get('ocr_id'): (i['name'], i['category']) for i in verified['items']}
        comparison['offers'] = {item_id: dict(offer, kept=retained.get(item_id) == (offer['name'], offer['category']))
                                for item_id, offer in offers.items()}
    changes = json.dumps(comparison, ensure_ascii=False, sort_keys=True)
    if not previous or previous[0] != changes:
        db.execute('INSERT INTO ocr_verification(run_id, changes) VALUES (?, ?)', (run_id, changes))


def recognition_quality(db):
    """One observation per reviewed run. Return counts, never OCR text or prices."""
    totals, periods = Counter(), defaultdict(Counter)
    for version, month, original, changes in db.execute('''
        SELECT r.version, substr(r.captured, 1, 7), r.original, v.changes
        FROM ocr_run r JOIN ocr_verification v ON v.id=(
            SELECT max(id) FROM ocr_verification WHERE run_id=r.id)
    '''):
        diff = json.loads(changes)
        removed = set(diff['removed'])
        offers = diff.get('offers', {})
        counts = Counter(receipts=1, added=len(diff['added']), removed=len(removed),
                         offered=len(offers), kept=sum(o['kept'] for o in offers.values()),
                         receipt_total=int('total' not in diff['receipt']))
        for item in json.loads(original)['items']:
            if item['ocr_id'] in removed:
                continue
            counts['items'] += 1
            edits = diff['items'].get(item['ocr_id'], {})
            for field in ITEM_FIELDS:
                if field == 'package_size':
                    size = item[field] if field in item else package_size(item['name'])
                    if not size and field not in edits:
                        continue
                    counts['packs'] += 1
                counts[field] += int(field not in edits)
        totals.update(counts)
        periods[month, version].update(counts)
    return dict(total=dict(totals), periods=[dict(month=month, version=version, **periods[month, version])
                                            for month, version in sorted(periods, reverse=True)])

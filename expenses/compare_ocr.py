"""Read-only OCR replay against a stopped ledger copy, not the live Store."""

import argparse
from collections import Counter
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

from correction_memory import add_origins, recognition
from ledger import ocr
from verification_history import OCR_VERSION, same_value


def metrics(actual, expected, hints, evidence, names_summary):
    # A missing row must not shift all subsequent comparisons. Report exact
    # whole-receipt agreement for each ordered column rather than guessing IDs.
    items = actual['items']
    approved = expected['items']
    result = {field: actual[field] == expected[field] for field in ('shop', 'purchased', 'total')}
    result['count'] = len(items) == len(approved)
    for field in ('unit', 'quantity', 'unit_price', 'total', 'package_size', 'name'):
        result['items_' + field] = result['count'] and all(
            same_value(field, item.get(field), target.get(field)) for item, target in zip(items, approved))
    approved_names = [target['name'] for target in approved]
    if result['items_total']:
        names_summary['comparable_rows'] += len(items)
        names_summary['original_matches'] += sum(item['name'] == name for item, name in zip(items, approved_names))
    for mode in ('prefill', 'suggested'):
        names = []
        for item in items:
            item_id = item['ocr_id']
            use_hint = mode == 'suggested' or evidence.get(item_id, {}).get('prefill')
            names.append(hints.get(item_id, item)['name'] if use_hint else item['name'])
        result[mode + '_names'] = names == approved_names
        if result['items_total']:
            names_summary[mode + '_matches'] += sum(a == b for a, b in zip(names, approved_names))
            names_summary[mode + '_changes'] += sum(a != b['name'] for a, b in zip(names, items))
    return result


def replay(directory):
    path = (directory / 'ledger.sqlite3').resolve()
    if any(Path(str(path) + suffix).exists() for suffix in ('-wal', '-journal')):
        raise ValueError('Use a stopped, checkpointed copy of the ledger')
    results = {}
    names = Counter()
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        db.row_factory = sqlite3.Row
        for row in db.execute("SELECT id, ext, shop, purchased, total, items FROM receipt WHERE status='approved' ORDER BY id"):
            expected = dict(row)
            expected['items'] = json.loads(row['items'])
            photo = directory / 'photos' / (row['id'] + '.' + row['ext'])
            fingerprint = hashlib.sha256(photo.read_bytes())
            fingerprint.update(json.dumps(expected, sort_keys=True).encode())
            actual, _ = ocr(photo)
            # Hold out the receipt being evaluated, including all its aliases.
            draft = dict(actual, items=add_origins(actual['items']), id=row['id'], status='review')
            hints, evidence = recognition(db, draft)
            results[fingerprint.hexdigest()] = metrics(draft, expected, hints, evidence, names)
    if not results:
        raise ValueError('No approved receipts to compare')
    return dict(version=OCR_VERSION, receipts=len(results), results=results, names=dict(names),
                passed={field: sum(row[field] for row in results.values()) for field in next(iter(results.values()))})


def regressions(previous, current):
    if previous.keys() != current.keys():
        raise ValueError('Use exactly the same approved receipts and photos as the baseline')
    return {rid: lost for rid, row in previous.items()
            if (lost := [field for field, passed in row.items() if passed and not current[rid][field]])}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, required=True)
    parser.add_argument('--baseline', type=Path)
    args = parser.parse_args()
    report = replay(args.data)
    if args.baseline:
        baseline = json.loads(args.baseline.read_text())
        report['regressions'] = regressions(baseline['results'], report['results'])
    print(json.dumps(report, indent=2))
    if report.get('regressions'):
        raise SystemExit(1)

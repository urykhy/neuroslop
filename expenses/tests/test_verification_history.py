from io import BytesIO
import json
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

from ledger import Store
from verification_history import OCR_VERSION


class VerificationHistoryTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Store(directory.name)
        self.rid = str(uuid4())
        self.store.ingest(self.rid, BytesIO(b'\xff\xd8\xffmock'))
        self.recognize('first')

    def recognize(self, raw):
        item = dict(name='Хле6', category='Другое', quantity='1.000', unit='шт',
                    unit_price=5000, total=5000, package_size=None)
        data = dict(shop='Shop', purchased='2026-12-29T19:24', total=10000,
                    items=[item, dict(item, ocr_warning='Unclear')])
        self.assertTrue(self.store.process_next(lambda path: (data, raw)))

    def approve(self, payload):
        with self.store.db() as db:
            row = db.execute('SELECT * FROM receipt WHERE id=?', (self.rid,)).fetchone()
            self.store.approve(db, row, payload)

    def changes(self):
        with self.store.db() as db:
            return [json.loads(row[0]) for row in db.execute('SELECT changes FROM ocr_verification ORDER BY id')]

    def test_compare_all_fields_after_reordering_duplicate_names(self):
        draft = self.store.detail(self.rid)
        first, second = draft['items']
        draft.update(shop='Market', purchased='2026-12-29T19:25', total=12000)
        draft['items'].reverse()
        first.update(quantity='1')
        second.update(name='Хлеб', category='Продукты', unit='кг', quantity='0.5', total=7000,
                      unit_price=14000, package_size=dict(amount=500, unit='г'), ocr_name='forged')
        self.approve(draft)
        review, = self.changes()
        self.assertEqual(set(review['receipt']), {'shop', 'purchased', 'total'})
        self.assertEqual(review['receipt']['total'], {'before': 10000, 'after': 12000})
        self.assertEqual(list(review['items']), [second['ocr_id']])
        fields = review['items'][second['ocr_id']]
        self.assertEqual(set(fields), {'name', 'category', 'quantity', 'unit', 'total', 'unit_price', 'package_size'})
        self.assertEqual(fields['name'], {'before': 'Хле6', 'after': 'Хлеб'})
        self.assertEqual(fields['package_size'], {'before': None, 'after': dict(amount=500, unit='г')})
        with self.store.db() as db:
            run = db.execute('SELECT * FROM ocr_run').fetchone()
            self.assertEqual((run['version'], run['raw']), (OCR_VERSION, 'first'))
            original = json.loads(run['original'])
            self.assertEqual(original['items'][1]['ocr_warning'], 'Unclear')
            self.assertEqual(original['items'][1]['unit_price'], 5000)
        self.assertNotIn('original', self.store.detail(self.rid))

    def test_unchanged_review_repeated_save_and_later_edits(self):
        draft = self.store.detail(self.rid)
        self.approve(draft)
        self.approve(draft)
        self.assertEqual(self.changes(), [dict(receipt={}, items={}, added=[], removed=[])])
        removed = draft['items'].pop()
        added = dict(name='Сок', category='Продукты', quantity='1', unit='шт', unit_price=5000,
                     total=5000, package_size=None)
        draft['items'].append(added)
        self.approve(draft)
        draft['items'][0]['name'] = 'Хлеб'
        self.approve(draft)
        _, second, third = self.changes()
        self.assertEqual(second['removed'], [removed['ocr_id']])
        self.assertEqual(second['added'], [added])
        self.assertEqual(third['added'], [added])
        self.assertEqual(third['removed'], second['removed'])
        self.assertEqual(len(third['items']), 1)

    def test_retry_uses_latest_run_only_and_delete_cascades(self):
        stale = self.store.detail(self.rid)
        with self.store.db() as db:
            db.execute("UPDATE receipt SET status='pending'")
        self.recognize('retry')
        with self.assertRaises(ValueError):
            self.approve(stale)
        self.assertFalse(self.changes())
        self.approve(self.store.detail(self.rid))
        with self.store.db() as db:
            rows = db.execute('''SELECT raw, count(v.id) FROM ocr_run r LEFT JOIN ocr_verification v
                                 ON v.run_id=r.id GROUP BY r.id ORDER BY r.id''')
            self.assertEqual([tuple(row) for row in rows], [('first', 0), ('retry', 1)])
            db.execute('DELETE FROM receipt')
            self.assertFalse(db.execute('SELECT 1 FROM ocr_run').fetchone())
        self.assertFalse(self.changes())

    def test_quality_counts_retained_rows_and_applicable_fields_only(self):
        draft = self.store.detail(self.rid)
        draft['items'].pop()
        draft['items'][0].update(package_size=dict(amount=350, unit='г'), unit_price=5100)
        draft['items'].append(dict(name='Сок', category='Продукты', quantity='1', unit='шт',
                                   unit_price=5000, total=5000, package_size=None))
        self.approve(draft)
        counts = self.store.snapshot()['quality']['total']
        self.assertEqual((counts['items'], counts['added'], counts['removed']), (1, 1, 1))
        self.assertEqual((counts['packs'], counts['package_size']), (1, 0))
        self.assertEqual((counts['unit_price'], counts['total'], counts['quantity']), (0, 1, 1))
        with self.store.db() as db:
            db.execute('DELETE FROM receipt')
        self.assertEqual(self.store.snapshot()['quality'], dict(total={}, periods=[]))

    def test_migration_only_captures_unapproved_drafts_once(self):
        with self.store.db() as db:
            db.execute('DELETE FROM ocr_run')
        for _ in range(2):
            self.store = Store(self.store.path)
        with self.store.db() as db:
            self.assertEqual([r[0] for r in db.execute('SELECT version FROM ocr_run')], ['legacy'])
        self.approve(self.store.detail(self.rid))
        with self.store.db() as db:
            db.execute('DELETE FROM ocr_run')
        self.store = Store(self.store.path)
        self.approve(self.store.detail(self.rid))
        self.assertFalse(self.changes())


if __name__ == '__main__':
    unittest.main()

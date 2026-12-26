from io import BytesIO
from tempfile import TemporaryDirectory
from uuid import uuid4
import json
import unittest

import cherrypy
from ledger import Store, API


SHOP = 'Перекрёсток'
RAW_NAME = 'SS10ALMETTE СЫР TB.Ban. TON/6a3. 150°'
CORRECTED = 'Almette — творожный сыр, вяленые томаты и базилик, 150 г'


class CorrectionMemoryTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name)

    def draft(self, name=RAW_NAME, shop=SHOP, price=13999, size=None):
        rid = str(uuid4())
        self.store.ingest(rid, BytesIO(b'\xff\xd8\xffmock-photo'))
        data = dict(shop=shop, purchased='2026-12-14T20:05', total=price,
                    items=[dict(name=name, quantity='1', unit='шт', unit_price=price, total=price,
                                package_size=size, category='Другое')])
        self.assertTrue(self.store.process_next(lambda path: (data, name)))
        return rid

    def approve(self, rid, **changes):
        payload = self.store.detail(rid)
        payload['items'][0].update(changes)
        with self.store.db() as db:
            row = db.execute('SELECT * FROM receipt WHERE id=?', (rid,)).fetchone()
            self.store.approve(db, row, payload)

    def test_exact_and_similar_suggestions_do_not_transfer_money(self):
        old = self.draft()
        self.approve(old, name=CORRECTED, category='Продукты', ocr_name='forged source')
        self.store = Store(self.store.path)
        for raw, kind in [(RAW_NAME.lower(), 'exact'), (RAW_NAME.replace('ALMETTE', 'ALMETE'), 'similar')]:
            new = self.store.detail(self.draft(name=raw, price=15999))
            item = new['items'][0]
            self.assertEqual(new['suggestions'][item['ocr_id']], dict(name=CORRECTED, category='Продукты', kind=kind))
            self.assertEqual((item['name'], item['category'], item['unit_price'], item['quantity'], item['total']),
                             (raw, 'Другое', 15999, '1', 15999))
            self.assertNotIn('ocr_name', item)
        for raw, shop in [(RAW_NAME.replace('150', '250'), SHOP), (RAW_NAME, 'Магнит')]:
            self.assertFalse(self.store.detail(self.draft(name=raw, shop=shop))['suggestions'])

    def test_merge_preserves_receipt_lines_and_updates_search_and_suggestions(self):
        self.approve(self.draft('Молоко'))
        first = self.draft('Молко', price=12000)
        self.approve(first, category='Продукты')
        second = self.draft('МОЛКО', shop='Магнит')
        self.approve(second)
        pack = self.draft('Молко', size=dict(amount=500, unit='мл'))
        self.approve(pack)
        litre = self.draft('Молко')
        self.approve(litre, unit='л')
        draft = self.draft('Молко')
        before = self.store.snapshot()
        request = dict(source='Молко', target='Молоко', unit='шт', package_size=None, count=2)
        for change in (dict(count=1), dict(target='Missing')):
            with self.assertRaises(cherrypy.HTTPError) as error:
                self.store.merge_products(request | change)
            self.assertEqual(error.exception.code, 409)
            self.assertEqual(self.store.snapshot(), before)
        self.assertEqual(self.store.merge_products(request), {'merged': 2})
        for receipt in before['receipts']:
            if receipt['id'] in (first, second):
                receipt['items'][0]['name'] = 'Молоко'
        self.assertEqual(self.store.snapshot(), before)
        self.assertIn(second, API(self.store).search('Молоко'))
        # Other stores and conflicting reviews must not supply a correction.
        self.assertFalse(self.store.detail(draft)['suggestions'])
        new = self.store.detail(self.draft('МОЛКО', shop='Магнит'))
        self.assertEqual(new['suggestions'][new['items'][0]['ocr_id']]['name'], 'Молоко')

    def test_batch_merge_checks_each_count_before_renaming_any_product(self):
        for name in ('Milk', 'Mlk', 'Milkk', 'MILKK'):
            self.approve(self.draft(name))
        before = self.store.snapshot()
        request = dict(target='Milk', unit='шт', package_size=None,
                       sources=[dict(name='Mlk', count=2), dict(name='Milkk', count=1)])
        with self.assertRaises(cherrypy.HTTPError) as error:
            self.store.merge_products(request)
        self.assertEqual(error.exception.code, 409)
        self.assertEqual(self.store.snapshot(), before)
        request['sources'] = [dict(name='Mlk', count=1), dict(name='Milkk', count=2)]
        self.assertEqual(self.store.merge_products(request), {'merged': 3})
        for receipt in before['receipts']:
            receipt['items'][0]['name'] = 'Milk'
        self.assertEqual(self.store.snapshot(), before)

    def test_merge_under_new_name_requires_all_matching_products_to_be_checked(self):
        for name in ('Milk', 'Mlk', 'Whole milk'):
            self.approve(self.draft(name))
        before = self.store.snapshot()
        request = dict(unit='шт', package_size=None, sources=[dict(name='Milk', count=1), dict(name='Mlk', count=1)])
        for name, status in [(' ', 400), ('a' * 251, 400), ('WHOLE MILK', 409)]:
            with self.subTest(name=name), self.assertRaises(cherrypy.HTTPError) as error:
                self.store.merge_products(dict(request, new_name=name))
            self.assertEqual(error.exception.code, status)
            self.assertEqual(self.store.snapshot(), before)
        self.assertEqual(self.store.merge_products(dict(request, new_name=' Fresh milk ')), {'merged': 2})
        for receipt in before['receipts']:
            if receipt['items'][0]['name'] != 'Whole milk':
                receipt['items'][0]['name'] = 'Fresh milk'
        self.assertEqual(self.store.snapshot(), before)

    def test_single_product_rename_does_not_merge_an_unselected_product(self):
        for name in ('Milk', 'MILK', 'Juice'):
            self.approve(self.draft(name))
        request = dict(unit='шт', package_size=None, sources=[dict(name='Milk', count=2)])
        with self.assertRaises(cherrypy.HTTPError) as error:
            self.store.merge_products(dict(request, new_name='Juice'))
        self.assertEqual(error.exception.code, 409)
        self.assertEqual(self.store.merge_products(dict(request, new_name='Fresh milk')), {'merged': 2})
        self.assertCountEqual([r['items'][0]['name'] for r in self.store.snapshot()['receipts']],
                              ['Fresh milk', 'Fresh milk', 'Juice'])

    def test_merge_different_sizes_preserves_packs_unless_explicitly_corrected(self):
        small, large = (dict(amount=n, unit='мл') for n in (250, 500))
        for name, pack in [('Milk', small), ('Mlk', large), ('Mlk', None)]:
            self.approve(self.draft(name, size=pack))
        request = dict(unit='шт', new_name='Milk', variants=[
            dict(name='Milk', count=1, package_size=small),
            dict(name='Mlk', count=1, package_size=large)])
        before = self.store.snapshot()
        with self.assertRaises(cherrypy.HTTPError) as error:
            self.store.merge_products(dict(request, result_size=dict(amount=999, unit='мл')))
        self.assertEqual(error.exception.code, 400)
        self.assertEqual(self.store.snapshot(), before)
        self.store.merge_products(request)
        for receipt in before['receipts']:
            if receipt['items'][0]['package_size'] == large:
                receipt['items'][0]['name'] = 'Milk'
        self.assertEqual(self.store.snapshot(), before)

        request['variants'][1]['name'] = 'Milk'
        request['result_size'] = small
        self.store.merge_products(request)
        for receipt in before['receipts']:
            if receipt['items'][0]['package_size'] == large:
                receipt['items'][0]['package_size'] = small
        self.assertEqual(self.store.snapshot(), before)

    def test_category_only_and_manual_price_changes(self):
        old = self.draft()
        self.approve(old, unit_price=1, total=1)
        new = self.draft()
        self.assertFalse(self.store.detail(new)['suggestions'])
        self.approve(old, category='Продукты')
        suggestion = next(iter(self.store.detail(new)['suggestions'].values()))
        self.assertEqual(suggestion, dict(name=RAW_NAME, category='Продукты', kind='exact'))

    def test_legacy_pack_in_title_matches_only_same_separate_size(self):
        self.approve(self.draft('Cns Багет чесночный 158г'), name='Багет чесночный')
        for grams in (158, 180):
            rid = self.draft('СПз Багет чесночный', size=dict(amount=grams, unit='г'))
            hints = self.store.detail(rid)['suggestions']
            self.assertEqual([s['name'] for s in hints.values()], ['Багет чесночный'] if grams == 158 else [])

    def test_conflict_blocks_guess_and_deleted_examples_are_removed(self):
        old = self.draft()
        self.approve(old, name=CORRECTED)
        other = self.draft()
        self.approve(other, name='Другой сыр')
        new = self.draft()
        self.assertFalse(self.store.detail(new)['suggestions'])
        with self.store.db() as db:
            db.execute('DELETE FROM receipt WHERE id=?', (other,))
            self.assertFalse(db.execute('SELECT 1 FROM correction_example WHERE receipt_id=?', (other,)).fetchone())
        self.assertTrue(self.store.detail(new)['suggestions'])
        self.approve(old, name=RAW_NAME, category='Другое')
        self.assertFalse(self.store.detail(new)['suggestions'])

    def test_migrates_an_old_review_but_does_not_infer_old_approved_names(self):
        rid = self.draft()
        self.approve(rid, name=CORRECTED)
        before = self.draft()
        with self.store.db() as db:
            for value in (rid, before):
                original = self.store.detail(value)['items'][0]
                original.pop('ocr_id')
                db.execute('UPDATE receipt SET items=? WHERE id=?', (json.dumps([original]), value))
        self.store = Store(self.store.path)
        self.assertIn('ocr_id', self.store.detail(before)['items'][0])
        self.assertNotIn('ocr_id', self.store.detail(rid)['items'][0])

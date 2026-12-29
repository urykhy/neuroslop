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

    def test_known_goods_recover_noisy_print_without_changing_draft(self):
        cases = [
            ('4765Bona БОРЖОМИ МИН.ГИДРОКаР .9.757', 'Боржоми', 'ЗобБола боржоми мин .гиапрокар', 750, 'мл'),
            ('ЧББбСИоБ . КЕТЧУП NEYO викат. 3009г', 'Кетчуп Лечо', 's770C NOB. Кетчуп ЛЕЧО в/кат', 300, 'г'),
            ('С.ВКТ.Бруск.из BAN.T.C кеш', 'Брускетта из вяленых томатов с кешью',
             '7939СВЕТ.БРУСК Из вял.Т,С кеш', 150, 'г'),
        ]
        for old, approved, new, amount, unit in cases:
            with self.subTest(product=approved):
                pack = dict(amount=amount, unit=unit)
                self.approve(self.draft(old, size=pack), name=approved, category='Продукты')
                receipt = self.store.detail(self.draft(new, size=pack, price=2468))
                item, = receipt['items']
                self.assertEqual(receipt['suggestions'][item['ocr_id']],
                                 dict(name=approved, category='Продукты', kind='similar'))
                self.assertEqual((item['name'], item['category'], item['package_size'], item['unit_price']),
                                 (new, 'Другое', pack, 2468))

    def test_unchanged_approved_title_can_fix_a_new_typo(self):
        self.approve(self.draft('Кефир Простоквашино'))
        receipt = self.store.detail(self.draft('Кефир Простоквашиио'))
        self.assertEqual(next(iter(receipt['suggestions'].values()))['name'], 'Кефир Простоквашино')

    def test_prefill_requires_repeated_exact_print_and_compatible_price(self):
        pack = dict(amount=350, unit='г')
        def purchase(price):
            return self.draft('Хле6 зерновой', price=price, size=pack)

        def evidence(rid):
            receipt = self.store.detail(rid)
            return receipt['recognition'][receipt['items'][0]['ocr_id']]

        self.approve(purchase(9000), name='Хлеб зерновой')
        draft = purchase(9600)
        self.assertFalse(evidence(draft)['prefill'])
        second = purchase(10000)
        self.approve(second, name='Хлеб зерновой')
        self.assertTrue(evidence(draft)['prefill'])
        self.assertGreaterEqual(evidence(draft)['confidence'], 95)
        self.assertEqual(self.store.detail(draft)['items'][0]['name'], 'Хле6 зерновой')
        odd = purchase(96000)
        self.assertFalse(evidence(odd)['prefill'])
        self.assertTrue(evidence(odd)['unusual_price'])
        self.assertEqual(evidence(odd)['typical_price'], 9500)
        self.assertEqual(self.store.detail(odd)['items'][0]['unit_price'], 96000)
        with self.store.db() as db:
            db.execute('DELETE FROM receipt WHERE id=?', (second,))
        self.assertFalse(evidence(draft)['prefill'])
        self.assertFalse(evidence(odd)['unusual_price'])

    def test_learning_requires_repeated_unambiguous_letter_edits(self):
        self.approve(self.draft('Сахар'))
        draft = self.draft('Сажар')
        self.approve(self.draft('Жлеб'), name='Хлеб')
        self.assertFalse(self.store.detail(draft)['suggestions'])
        self.approve(self.draft('Мажра'), name='Махра')
        receipt = self.store.detail(draft)
        hint, = receipt['suggestions'].values()
        self.assertEqual(hint['name'], 'Сахар')
        self.assertFalse(next(iter(receipt['recognition'].values()))['prefill'])
        self.approve(self.draft('Кожка'), name='Кошка')
        self.assertFalse(self.store.detail(draft)['suggestions'])

    def test_quality_uses_latest_review_and_excludes_unverified_hints(self):
        self.approve(self.draft('Булка белая'), name='Булочка белая')
        rid = self.draft('Булка белая')
        self.approve(rid, name='Булочка белая')
        quality = self.store.snapshot()['quality']
        self.assertEqual(quality['total']['offered'], 1)
        self.assertEqual(quality['total']['kept'], 1)
        self.approve(rid, name='Булка белая')
        quality = self.store.snapshot()['quality']
        self.assertEqual(quality['total']['receipts'], 2)
        self.assertEqual(quality['total']['name'], 1)
        self.assertEqual(quality['total']['kept'], 0)
        self.assertEqual(quality['periods'][0]['offered'], 1)
        self.assertNotIn('Булка', json.dumps(quality, ensure_ascii=False))

    def test_client_cannot_invent_an_accepted_suggestion(self):
        rid = self.draft('Печенье')
        draft = self.store.detail(rid)
        draft['suggestions'][draft['items'][0]['ocr_id']] = dict(name='Печенье', category='Другое', kind='exact')
        with self.store.db() as db:
            row = db.execute('SELECT * FROM receipt WHERE id=?', (rid,)).fetchone()
            self.store.approve(db, row, draft)
        self.assertEqual(self.store.snapshot()['quality']['total']['offered'], 0)

    def test_known_goods_require_same_shop_unit_pack_and_printed_numbers(self):
        pack = dict(amount=250, unit='г')
        self.approve(self.draft('СЫР творожн. 5%', size=pack), name='Сыр творожный 5%', category='Продукты')
        self.approve(self.draft('Творог деревенский', size=pack), name='Творог натуральный', unit='кг')
        for raw, size, shop in [('СЫР творожн. 5%', dict(amount=500, unit='г'), SHOP),
                                ('Сыр творожный 5%', None, SHOP), ('Сыр творожный 9%', pack, SHOP),
                                ('Сыр творожный 5%', pack, 'Магнит'), ('Творог натуральный нар', pack, SHOP)]:
            with self.subTest(raw=raw, size=size, shop=shop):
                self.assertFalse(self.store.detail(self.draft(raw, size=size, shop=shop))['suggestions'])

    def test_casing_variants_agree_but_competing_products_block_a_suggestion(self):
        pack = dict(amount=350, unit='г')
        self.approve(self.draft('КОЛОМ. хлеб ДАНИЛОВСКИЙ нар', size=pack), name='хлеб ДАНИЛОВСКИЙ')
        self.approve(self.draft('Колон.хлеб даниловский нар', size=pack), name='Хлеб даниловский')
        draft = self.draft('алом.Хлеб ДАНИЛОВСКИЙ нар', size=pack)
        hint, = self.store.detail(draft)['suggestions'].values()
        self.assertEqual(hint['name'].lower(), 'хлеб даниловский')
        self.approve(self.draft('Другой хлеб', size=pack), name='Хлеб даниловский нар')
        self.assertFalse(self.store.detail(draft)['suggestions'])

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

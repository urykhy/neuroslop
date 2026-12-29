from decimal import Decimal
from pathlib import Path
from shutil import which
import unittest

from ledger import ocr, parse_receipt
from package_measure import ocr_package_size, package_size, without_ocr_measure
from receipt_blocks import clean_name, confirmed_payment, evidence_rows, expression, join_wrapped
from receipt_layout import (Line, Word, consensus_table, net_expression, numeric_item, pair_rows,
                            preferred_size, proofread_name, repeated_price_table)
from receipt_split_columns import split_values


def line(text, y):
    return Line((Word(text, 20, y, 300, 30),))


class ReceiptLayoutTest(unittest.TestCase):
    def test_faint_tax_labels_photo(self):
        photo = Path(__file__).resolve().parents[1] / '6f40a724-6f65-422a-894c-c73d25419cc0.jpg'
        if not photo.is_file():
            photo = photo.with_name('IMG_123.jpg')
        if not photo.is_file() or not which('tesseract'):
            self.skipTest('Original photo and Tesseract rus+eng are needed for the OCR regression')
        receipt, _ = ocr(photo)
        self.assertEqual(receipt['shop'], 'Перекрёсток')
        self.assertEqual(receipt['purchased'], '2026-12-29T19:24')
        self.assertEqual(receipt['total'], 239685)
        items = receipt['items']
        prices = [18999, 30999, 28999, 10999, 46999, 13999, 11499, 8999, 7499, 7499, 6999, 27999, 9999, 1199]
        self.assertEqual([i['unit_price'] for i in items], prices)
        self.assertEqual([i['quantity'] for i in items], ['1'] * 10 + ['2'] + ['1'] * 3)
        self.assertEqual([i['unit'] for i in items], ['шт'] * 14)
        self.assertEqual([i['total'] for i in items], prices[:10] + [13998] + prices[11:])
        grams = [200, 90, 300, 150, 150, 950, 350, 180, 180, 35, 200, 240]
        self.assertEqual([i['package_size'] for i in items], [dict(amount=750, unit='мл')] +
                         [dict(amount=n, unit='г') for n in grams] + [None])
        for idx, word in [(0, 'боржоми'), (1, 'пирог'), (3, 'кетчуп'), (7, 'хлеб'), (11, 'гранола'), (13, 'пакет')]:
            self.assertIn(word, items[idx]['name'].lower())

    def test_discounted_table_needs_repeated_net_expression_and_known_total(self):
        def scan(text, y=100):
            row = Line((Word('109.90', 10, y, 80, 30), Word(text, 220, y, 120, 30)))
            return [('Хлеб 350г', row)]

        def recover(scans, total=15980):
            return consensus_table(scans, 180, 30, total, lambda word: False)

        good, clipped, conflict = scan('79.90*2'), scan('79,902', 104), scan('79.90*4')
        item, = recover([good, clipped, conflict])
        self.assertEqual((item['unit_price'], item['quantity'], item['total']), (7990, '2', 15980))
        self.assertIn('ocr_warning', item)
        weighed, = consensus_table([good, clipped], 180, 30, 15980, lambda word: False,
                                   [(65, 'шт'), (116, 'кг')])
        self.assertEqual(weighed['unit'], 'кг')
        for scans in ([good], [clipped, clipped], [good, clipped, conflict, conflict], [good, scan('79.90*2', 145)]):
            with self.subTest(scans=scans):
                self.assertEqual(recover(scans), [])
        self.assertEqual(recover([good, clipped], 15981), [])
        self.assertEqual(recover([good, clipped], None), [])
        self.assertIsNone(net_expression(Line((Word('0.751', 220, 100, 80, 30),)), 180))

    def test_payment_requires_matching_footer_and_column_at_same_height(self):
        footer = [line('КИ? =410, 50', 100)]
        self.assertTrue(confirmed_payment(footer, [(115, 41050)], 30, 41050))
        self.assertFalse(confirmed_payment(footer, [(155, 41050)], 30, 41050))
        self.assertFalse(confirmed_payment(footer, [(115, 41050)], 30, 41000))
        self.assertFalse(confirmed_payment(footer, [(115, 41000)], 30, 41050))
        self.assertFalse(confirmed_payment([line('410.50', 100)], [(115, 41050)], 30, 41050))
        self.assertFalse(confirmed_payment([line('410.50*1 ШТ. =410.50', 100)], [(115, 41050)], 30, 41050))

    def test_folded_block_photo(self):
        photo = Path(__file__).resolve().parents[1] / 'IMG_20261226_155103.jpg'
        if not photo.is_file() or not which('tesseract'):
            self.skipTest('Original photo and Tesseract rus+eng are needed for the OCR regression')
        result, _ = ocr(photo)
        self.assertEqual(result['shop'], 'АРГО')
        self.assertEqual(result['purchased'], '2026-12-26T15:42')
        self.assertEqual(result['total'], 185700)
        expected = [13000, 12000, 15500, 23500, 28000, 600, 7500, 28500, 15000, 19600, 9500, 5500, 7500]
        items = result['items']
        self.assertEqual([i['total'] for i in items], expected)
        self.assertEqual([i['unit_price'] for i in items], expected)
        self.assertEqual([i['quantity'] for i in items], ['1'] * len(expected))
        for item, word in zip(items, ('капуста', 'сметана', 'нектар', 'вода', 'сыр', 'пакет', 'хлеб',
                                      'кешью', 'сыр', 'вареники', 'halls', 'fruit-tella', 'skittles')):
            self.assertIn(word, item['name'].lower())
        self.assertEqual(items[0]['package_size'], dict(amount=450, unit='г'))
        self.assertEqual(items[2]['package_size'], dict(amount=1000, unit='мл'))

    def test_damaged_table_requires_price_confirmation_and_balanced_total(self):
        text = 'Скидка Цена Кол-во Итого\nХлеб\nНАС 10% 85.99 85 .99*1 Шт 85.93\nИТОГ:'
        self.assertEqual(repeated_price_table(text, 8599)[0]['total'], 8599)
        self.assertEqual(repeated_price_table(text, 8593), [])
        self.assertEqual(repeated_price_table(text.replace('85.99', '95.99'), 8599), [])

    def test_damaged_discount_header_photo(self):
        photo = Path(__file__).resolve().parents[1] / 'IMG_20261225_195948.jpg'
        if not photo.exists() or not which('tesseract'):
            self.skipTest('Original photo and Tesseract rus+eng are needed for the OCR regression')
        receipt, _ = ocr(photo)
        items = receipt['items']
        self.assertEqual(receipt['total'], 298187)
        self.assertEqual([i['total'] for i in items], [18999, 35999, 46999, 26999, 40999, 8599, 9799,
                                                      13999, 35999, 31999, 18999, 7599, 1199])
        self.assertEqual(items[0]['name'], 'Вода боржоми')
        self.assertEqual(items[0]['package_size'], dict(amount=750, unit='мл'))

    def test_combination_tablets_photo(self):
        photo = Path(__file__).resolve().parents[1] / 'IMG_20261225_195952.jpg'
        if not photo.exists() or not which('tesseract'):
            self.skipTest('Original photo and Tesseract rus+eng are needed for the OCR regression')
        receipt, _ = ocr(photo)
        self.assertEqual(receipt['total'], 435400)
        self.assertEqual([(i['name'], i['quantity'], i['unit_price'], i['total']) for i in receipt['items']],
                         [('Зенон, таблетки, 10+10мг', '1', 435400, 435400)])

    def test_positions_pair_wrapped_name_and_stop_at_footer(self):
        words = [line('НДС 10% 179.99 169.99*2', 185), line('СКИДКА НА ЧЕК 20.00', 225),
                 line('Сыр', 103), line('с томатами 150Г', 145),
                 line('Хлеб 350Г', 265), line('НДС 10% 99.99 99.99*1', 308)]
        rows = pair_rows(words, 70, 400, 30)
        self.assertEqual([(name, row.top) for name, row in rows], [('Сыр с томатами 150Г', 185)])

    def test_missing_tax_label_does_not_merge_two_names(self):
        words = [line('Орехи', 105), line('?? 10% 179.99 169.99', 145),
                 line('Хлеб', 185), line('НДС 10% 99.99', 225)]
        self.assertEqual([name for name, _ in pair_rows(words, 70, 300, 30)], ['Хлеб'])

    def test_table_header_is_not_a_wrapped_product_name(self):
        rows = [line('Цена AO скидки Скиака Цена Кол-во ИТОГО', 100), line('Вода 0.75л', 145)]
        self.assertEqual(clean_name(rows), 'Вода 0.75л')

    def test_broken_rate_and_fused_multiplier_still_locate_price_cells(self):
        for text, expected in [('HAC Zz, 119 11.9941', ['Пакет']), ('HAC Zz, 119', []), ('119 11.9941', [])]:
            with self.subTest(text=text):
                rows = pair_rows([line('Пакет', 100), line(text, 140)], 70, 200, 30)
                self.assertEqual([name for name, _ in rows], expected)

    def test_multiplication_disambiguates_conflicting_total_reads(self):
        result = numeric_item(dict(unit=['399.99'] * 3, total=['499.99'] * 2 + ['399.99'] * 2,
                                   qty=['4', '4'], unit_qty=['399.9941'] * 3))
        self.assertEqual(result, (39999, '1', 39999, True))
        weaker = numeric_item(dict(unit=['399.99'] * 3, total=['499.99'] * 2))
        self.assertEqual(weaker, (None, '', None, True))

    def test_fractional_quantity_uses_decimal_arithmetic(self):
        self.assertEqual(numeric_item(dict(unit_qty=['299.99*0.352'] * 2, total=['105.60'] * 2)),
                         (29999, '0.352', 10560, False))

    def test_explicit_size_and_no_size_guesses(self):
        self.assertEqual(package_size('4765Вода БОРЖОМИ мин.0.75Л'), dict(amount=750, unit='мл'))
        self.assertEqual(package_size('Масло 250мл'), dict(amount=250, unit='мл'))
        self.assertEqual(package_size('Чечевица 450г'), dict(amount=450, unit='г'))
        self.assertIsNone(package_size('SS10ALMETTE СЫР TB.Ban. TON/6a3. 150°'))
        self.assertIsNone(package_size('Сок 6×250мл'))
        self.assertEqual(preferred_size(dict(amount=3009, unit='г')), (None, True))
        self.assertEqual(package_size('Сыр 130гр'), dict(amount=130, unit='г'))
        measured = ocr_package_size('Вареники 6ООГР с картофелем')
        self.assertEqual(measured, dict(amount=600, unit='г'))
        self.assertEqual(without_ocr_measure('Вареники 6ООГР с картофелем', measured), 'Вареники с картофелем')
        self.assertIsNone(ocr_package_size('Марка ООГР'))
        self.assertEqual(without_ocr_measure('Сок 6×250мл', dict(amount=250, unit='мл')), 'Сок 6×250мл')

    def test_headerless_text_wraps_names_and_accepts_inline_weighed_goods(self):
        receipt = parse_receipt('''Кассовый чек
1 Хлеб с розмарином
и морской солью 250гр
НДС 5%
160.00*2 шт. =320.00
2 Яблоки 299,99 × 0,352 кг =105,60
3 Строка с противоречивой ценой 20.00*2 шт. =12.00
ИТОГ=425.60
1 Позиция после итога 10.00*1 шт. =10.00
''')
        self.assertEqual(receipt['total'], 42560)
        self.assertEqual([(i['name'], i['quantity'], i['unit'], i['total']) for i in receipt['items']],
                         [('Хлеб с розмарином и морской солью', '2', 'шт', 32000),
                          ('Яблоки', '0.352', 'кг', 10560)])
        self.assertEqual(receipt['items'][0]['package_size'], dict(amount=250, unit='г'))

    def test_independent_price_and_amount_reads_must_reconcile(self):
        price = (100, 450, *expression('196.001'))
        self.assertEqual(evidence_rows([price], [(110, 19600), (160, 15500)], 30),
                         [(100, 450, 19600, 1, 19600, False)])
        self.assertEqual(evidence_rows([price], [(110, 19609)], 30), [])
        self.assertEqual(evidence_rows([(100, 450, *expression('196.00*1'))], [], 30), [])

    def test_quantity_first_text_accepts_tax_class_suffix_and_strips_sku(self):
        receipt = parse_receipt('''Кассовый чек
[М] 4607174579668 Нектар 1л
1.000 * 300.90 = 300.90Б
1234567890123 Яблоки
0.352 * 299.99 = 105.60А
ИТОГ: 406.50
''')
        self.assertEqual([(i['name'], i['quantity'], i['unit_price'], i['total']) for i in receipt['items']],
                         [('Нектар', '1', 30090, 30090), ('Яблоки', '0.352', 29999, 10560)])
        self.assertEqual(receipt['items'][0]['package_size'], dict(amount=1000, unit='мл'))

    def test_split_column_one_digit_conflict_requires_printed_count_and_total(self):
        expressions = [(100, Decimal(1), 7999), (200, Decimal(2), 3000)]
        amounts = [(118, 7990), (119, 7990), (205, 6000)]
        rows = split_values(expressions, amounts, 30, expected_count=2, expected_total=13990)
        self.assertEqual(rows, [(100, 1, 7990, 7990, True), (200, 2, 3000, 6000, False)])
        for count, total in ((None, 13990), (2, None), (3, 13990), (2, 13991)):
            with self.subTest(count=count, total=total):
                self.assertEqual(split_values(expressions, amounts, 30, expected_total=total, expected_count=count), [])
        self.assertEqual(split_values(expressions, amounts[1:], 30, 13990, 2), [])

    def test_split_column_photo(self):
        photo = Path(__file__).resolve().parents[1] / 'IMG_20261220_130931.jpg'
        if not photo.is_file() or not which('tesseract'):
            self.skipTest('Original photo and Tesseract rus+eng are needed for the OCR regression')
        result, raw = ocr(photo)
        expected = [11990, 7990, 30090, 14490, 9990, 8690, 1900]
        self.assertEqual([i['total'] for i in result['items']], expected)
        self.assertEqual([i['unit_price'] for i in result['items']], expected)
        self.assertEqual([i['quantity'] for i in result['items']], ['1'] * len(expected))
        self.assertEqual(result['total'], 85140)
        self.assertEqual(result['purchased'], '2026-12-20T12:57')
        self.assertIn('Split-column OCR', raw)
        for item, word in zip(result['items'], ('хачапури', 'багет', 'нектар', 'чай', 'viola', 'very berry', 'пакет')):
            self.assertIn(word, item['name'].lower())
            self.assertNotRegex(item['name'], r'\d{7,}')

    def test_midword_wrap_only_repairs_unambiguous_dictionary_match(self):
        parts = ['Хлеб с, че', 'C*OKOM и солью']
        self.assertEqual(join_wrapped(parts, {'чесноком'}.__contains__), 'Хлеб с, чесноком и солью')
        self.assertEqual(join_wrapped(parts, {'чесноком', 'чессоком'}.__contains__), 'Хлеб с, че C*OKOM и солью')

    def test_proofreading_requires_aligned_ocr_evidence(self):
        known = {'вишня', 'черноплодная'}.__contains__
        self.assertEqual(proofread_name('Нектар ВИЩНЯ/ЧЕРНОЛЛОДНАЯ', ['Нектар ВИШНЯ/ЧЕРНОПЛОДНАЯ'], known),
                         'Нектар вишня/черноплодная')
        self.assertEqual(proofread_name('Нектар ВИЩНЯ', [], known), 'Нектар ВИЩНЯ')

    def test_headerless_photo(self):
        photo = Path(__file__).resolve().parents[1] / 'IMG_20261215_091510.jpg'
        if not photo.is_file() or not which('tesseract'):
            self.skipTest('Original photo and Tesseract rus+eng are needed for the OCR regression')
        result, raw = ocr(photo)
        expected = [16000, 19600, 15500, 600, 6000, 13000, 12000, 7500, 32000]
        self.assertEqual([item['total'] for item in result['items']], expected)
        self.assertEqual([item['quantity'] for item in result['items']], ['1'] * len(expected))
        self.assertEqual(result['total'], 122200)
        self.assertEqual(result['purchased'], '2026-12-15T09:08')
        self.assertIn('Item block OCR', raw)
        self.assertEqual(result['items'][0]['name'].lower(),
                         'baker house постный продукт хлебцы итальянские с розмарином, чесноком и морской солью')
        self.assertEqual(result['items'][0]['package_size'], dict(amount=250, unit='г'))
        self.assertEqual(result['items'][1]['name'], 'Вареники цезарь с картофелем и шпинатом')
        self.assertEqual(result['items'][1]['package_size'], dict(amount=600, unit='г'))
        self.assertEqual(result['items'][2]['name'], 'Добрый нектар яблоко/вишня/черноплодная рябина')
        self.assertEqual(result['items'][2]['package_size'], dict(amount=1000, unit='мл'))
        self.assertEqual(result['items'][4]['name'].lower(), 'фруттелла мармелад клубника-апельсин-лимон-малина-яблоко')
        self.assertEqual(result['items'][4]['package_size'], dict(amount=52, unit='г'))
        for i, word in [(1, 'вареники'), (2, 'нектар'), (3, 'пакет'), (5, 'капуста'), (6, 'сметана'), (7, 'хлеб')]:
            self.assertIn(word, result['items'][i]['name'].lower())

    def test_supplied_photo(self):
        photo = Path(__file__).resolve().parents[1] / 'IMG_20261214_203114.jpg'
        if not photo.is_file() or not which('tesseract'):
            self.skipTest('Original photo and Tesseract rus+eng are needed for the OCR regression')
        result, raw = ocr(photo)
        expected = [19999,39999,10999,63998,9799,13999,22999,23999,26999,10499,7599,13998,16999,1299]
        self.assertEqual([item['total'] for item in result['items']], expected)
        self.assertEqual([item['quantity'] for item in result['items']], ['2' if i in (3, 11) else '1' for i in range(14)])
        self.assertEqual(result['total'], sum(expected))
        self.assertIn('Item column OCR', raw)
        for i, size in [(0, dict(amount=750, unit='мл')), (8, dict(amount=450, unit='г')), (12, dict(amount=250, unit='мл'))]:
            self.assertEqual(result['items'][i]['package_size'], size)
        for i, word in [(0, 'боржоми'), (1, 'кешью'), (8, 'чечевица'), (10, 'багет'), (13, 'пакет')]:
            self.assertIn(word, result['items'][i]['name'].lower())

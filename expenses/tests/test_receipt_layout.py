from decimal import Decimal
from pathlib import Path
from shutil import which
import unittest

from ledger import ocr, parse_receipt
from package_measure import ocr_package_size, package_size, without_ocr_measure
from receipt_blocks import evidence_rows, expression, join_wrapped, proofread_name
from receipt_layout import Line, Word, numeric_item, pair_rows, preferred_size
from receipt_split_columns import split_values


def line(text, y):
    return Line((Word(text, 20, y, 300, 30),))


class ReceiptLayoutTest(unittest.TestCase):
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

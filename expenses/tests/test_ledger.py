from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import cherrypy
from PIL import Image
import zxingcpp

from ledger import Store, fiscal_qr, fts_query, parse_receipt, validated


ID = '1722b361-788d-4c12-8f3a-ad303eed333e'
SAMPLE = '''Перекрёсток
Яблоки красные 1 кг
НДС 10% 149.99 139.99*2 ШТ 279.98
Сыр 150Г
НДС 10% 159.99 139.99*1 ШТ 139.99
СКИДКА НА ЧЕК 30.00
ИТОГ: 419.97
14.12.26 20:05
'''


class LedgerTest(unittest.TestCase):
    def test_receipt_items_and_discount(self):
        value = parse_receipt(SAMPLE)
        self.assertEqual(value['purchased'], '2026-12-14T20:05')
        self.assertEqual(value['total'], 41997)
        self.assertEqual(sum(r['total'] for r in value['items']), value['total'])
        self.assertEqual(value['items'][0]['quantity'], '2')
        validated(value)
        with self.assertRaises(ValueError):
            validated({**value, 'total': 38997})

    def test_mixed_payment_is_not_total(self):
        self.assertIsNone(parse_receipt('НАЛИЧНЫМИ: 100.00 БЕЗНАЛИЧНЫМИ: 50.00')['total'])
        self.assertEqual(parse_receipt('0.00 БЕЗНАЛИЧНЫМИ:\n\n2831.84')['total'], 283184)

    def test_qr(self):
        code = zxingcpp.create_barcode('t=20261214T2005&s=2831.84&fn=12345678&i=123&fp=456&n=1', zxingcpp.BarcodeFormat.QRCode)
        img = Image.fromarray(zxingcpp.write_barcode_to_image(code, scale=4))
        self.assertEqual(fiscal_qr(img), {'purchased': '2026-12-14T20:05', 'total': 283184})

    def test_idempotent_ingest_and_search(self):
        with TemporaryDirectory() as directory:
            store = Store(Path(directory))
            photo = b'\xff\xd8\xffreceipt'
            store.ingest(ID, BytesIO(photo))
            store.ingest(ID, BytesIO(b'ignored for same ID'))
            self.assertEqual((store.photos / f'{ID}.jpg').read_bytes(), photo)
            self.assertEqual(len(store.snapshot()['receipts']), 1)
            self.assertTrue(store.process_next(lambda path: (parse_receipt(SAMPLE), SAMPLE)))
            self.assertFalse(store.process_next())
            with store.db() as db:
                result = db.execute('SELECT id FROM search WHERE search MATCH ?', (fts_query('яблоками'),)).fetchone()
                self.assertEqual(result['id'], ID)
                db.execute('INSERT INTO deleted VALUES (?)', (ID,))
            with self.assertRaises(cherrypy.HTTPError) as raised:
                store.ingest(ID, BytesIO(photo))
            self.assertEqual(raised.exception.code, 410)


if __name__ == '__main__':
    unittest.main()

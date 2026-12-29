from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

from compare_ocr import regressions, replay
from ledger import Store


class ReplayTest(unittest.TestCase):
    def test_replay_never_learns_from_the_receipt_being_scored(self):
        with TemporaryDirectory() as directory:
            store = Store(directory)
            item = dict(name='Хле6', category='Другое', quantity='1.0', unit='шт',
                        unit_price=5000, total=5000, package_size=None)
            data = dict(shop='Shop', purchased='2026-12-29T19:24', total=5000, items=[item])
            store.ingest('sample', BytesIO(b'\xff\xd8\xffmock'))
            store.process_next(lambda path: (data, 'first'))
            draft = store.detail('sample')
            draft['items'][0].update(name='Хлеб', quantity='1')
            with store.db() as db:
                store.approve(db, db.execute('SELECT * FROM receipt').fetchone(), draft)
            root = Path(directory)
            before = {p: p.read_bytes() for p in root.rglob('*') if p.is_file()}
            with patch('compare_ocr.ocr', return_value=(data, 'replay')):
                scores = replay(root)['passed']
            self.assertEqual(scores['items_quantity'], 1)
            self.assertEqual(scores['suggested_names'], 0)
            self.assertEqual({p: p.read_bytes() for p in root.rglob('*') if p.is_file()}, before)

    def test_regression_is_not_offset_by_a_different_receipt_improving(self):
        old = {'a': {'total': True}, 'b': {'total': False}}
        new = {'a': {'total': False}, 'b': {'total': True}}
        self.assertEqual(regressions(old, new), {'a': ['total']})
        with self.assertRaises(ValueError):
            regressions(old, {'a': new['a']})

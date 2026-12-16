import unittest

from model import Bookmark, import_bookmarks, load_bookmarks, move_one, reorder, retarget


A, B, C = Bookmark('A'), Bookmark('B', 'Custom name'), Bookmark('C')


class BookmarksTest(unittest.TestCase):
    def test_drag_relative_to_target_in_either_direction(self):
        order = [A, B, C]
        self.assertEqual(reorder(order, 'A', 'C', after=True), [B, C, A])
        self.assertEqual(reorder(order, 'C', 'A', after=False), [C, A, B])
        self.assertEqual(reorder(order, 'A', 'B', after=False), order)
        self.assertEqual(reorder(order, 'B', 'B', after=True), order)
        self.assertEqual(order, [A, B, C])

    def test_move_one_preserves_labels_and_does_not_wrap(self):
        order = [A, B, C]
        self.assertEqual(move_one(order, 'B', -1), [B, A, C])
        self.assertEqual(move_one(order, 'B', 1), [A, C, B])
        self.assertEqual(move_one(order, 'A', -1), order)
        self.assertEqual(move_one(order, 'C', 1), order)
        self.assertEqual(move_one(order, 'Missing', 1), order)

    def test_import_appends_existing_pages_in_legacy_order_without_overwriting_labels(self):
        legacy = {'bookmarks': '["C","Missing","B","C","A",null]',
                  'bookmarks_names': '{"B":"Old name","C":"Imported name"}'}
        exists = {'A', 'B', 'C'}.__contains__
        result = import_bookmarks([B], legacy, exists)
        self.assertEqual(result, [B, Bookmark('C', 'Imported name'), A])
        self.assertEqual(import_bookmarks(result, legacy, exists), result)
        self.assertEqual(legacy['bookmarks_names'], '{"B":"Old name","C":"Imported name"}')

    def test_import_accepts_typed_state_and_ignores_invalid_state(self):
        self.assertEqual(import_bookmarks([], {'bookmarks': ['B'], 'bookmarks_names': {'B': B.label}}, bool), [B])
        self.assertEqual(import_bookmarks([B], {'bookmarks': 'broken json'}, bool), [B])
        self.assertEqual(import_bookmarks([], {'bookmarks': ['A'], 'bookmarks_names': '[]'}, bool), [A])

    def test_load_skips_malformed_records(self):
        rows = [None, ('A', ''), ('B', None), ('A', 'Duplicate'), ('C', 'Bad path'), (1, '')]
        self.assertEqual(load_bookmarks(rows, {'A', 'B'}.__contains__), [A, Bookmark('B')])

    def test_rename_namespace_preserves_order_labels_and_unrelated_paths(self):
        order = [Bookmark('Work:Inbox', 'Inbox'), A, Bookmark('Work'), Bookmark('Workshop')]
        self.assertEqual(retarget(order, 'Work', 'Projects'),
                         [Bookmark('Projects:Inbox', 'Inbox'), A, Bookmark('Projects'), Bookmark('Workshop')])

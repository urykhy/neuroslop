import unittest

from layout_tray import LayoutsMissing, WindowLayouts


class WindowLayoutsTests(unittest.TestCase):
    def test_inherit_and_restore_each_window(self):
        state = WindowLayouts(('us', 'ru'), 0)
        self.assertIsNone(state.focus(10))
        self.assertEqual(state.toggle(), 1)
        self.assertIsNone(state.focus(20))
        self.assertEqual(state.layout, 'ru')
        state.changed(0)  # Existing keyboard shortcut.
        self.assertEqual(state.focus(10), 1)
        state.changed(1)  # Restore applied by the X11 backend.
        self.assertEqual(state.focus(20), 0)

    def test_closed_window_does_not_leave_state_for_reused_id(self):
        state = WindowLayouts(('us', 'ru'), 0)
        state.focus(10)
        state.changed(1)
        state.destroy(10)
        state.changed(0)
        self.assertNotIn(10, state.saved)
        self.assertIsNone(state.focus(10))
        self.assertEqual(state.layout, 'us')

    def test_toggle_only_english_and_russian_regardless_of_order(self):
        state = WindowLayouts(('ru', 'de', 'us'), 1)
        self.assertEqual(state.layout, 'de')
        self.assertEqual(state.toggle(), 2)
        self.assertEqual(state.toggle(), 0)
        self.assertEqual(state.toggle(), 2)

    def test_focus_on_desktop_does_not_replace_last_windows_layout(self):
        state = WindowLayouts(('us', 'ru'), 0)
        state.focus(10)
        state.focus(0)
        state.toggle()
        self.assertEqual(state.focus(10), 0)
        self.assertNotIn(0, state.saved)

    def test_reconfigure_discards_outdated_group_indices(self):
        state = WindowLayouts(('us', 'ru'), 0)
        state.focus(10)
        state.focus(20)
        state.configure(('ru', 'us'), 1)
        self.assertEqual(state.saved, {20: 1})
        self.assertEqual(state.layout, 'us')

    def test_missing_layout_has_setup_instructions(self):
        with self.assertRaisesRegex(LayoutsMissing, 'setxkbmap -layout us,ru'):
            WindowLayouts(('us',), 0)

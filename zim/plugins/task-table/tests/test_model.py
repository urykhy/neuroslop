import unittest

from model import caseless, change_priority, from_xml, project_and_tags, with_updates


def rows(text):
    return from_xml('<zim-tree>' + text + '</zim-tree>')


class TaskModelTest(unittest.TestCase):
    def test_priority_round_trip_preserves_markup_and_comments(self):
        xml = ('<zim-tree><ul><li bullet="unchecked-box"><strong>Task</strong>\n</li>'
               '<li bullet="*">Comment (A)</li></ul></zim-tree>')
        original, = from_xml(xml)
        changed = change_priority(xml, 0, original, 'C')
        task, = from_xml(changed)
        self.assertEqual((task.title, task.priority, task.comments), ('Task', 'C', ('Comment (A)',)))
        self.assertEqual(task.fingerprint, original.fingerprint)
        self.assertEqual(with_updates([original], [task], 42)[0].updated, 42)
        changed = change_priority(changed, 0, task, 'B')
        self.assertEqual(changed, xml.replace('</strong>', '</strong> (B)'))
        self.assertEqual(change_priority(changed, 0, from_xml(changed)[0], ''), xml)
        with self.assertRaises(ValueError):
            change_priority(changed, 0, original, 'A')

    def test_only_plain_trailing_priority_is_recognized(self):
        for title in ('Task (A) later', 'Task(B)', 'Task (D)', '<link>Task (C)</link>'):
            task, = rows(f'<ul><li bullet="unchecked-box">{title}</li></ul>')
            self.assertEqual(task.priority, '')

    def test_caseless_matching_handles_unicode_case_and_combining_marks(self):
        cases = [('CAFÉ', 'cafe\u0301'), ('Straße', 'STRASSE'), ('КЛИЕНТ', 'клиент')]
        for first, second in cases:
            with self.subTest(first=first, second=second):
                self.assertEqual(caseless(first), caseless(second))

    def test_project_and_tags_keep_folder_depth_and_underscores(self):
        cases = {
            'CPP/HTTP/asio_v2/basic_client.txt': ('HTTP', ('asio_v2', 'basic_client')),
            'CPP/Swagger/Redirect.txt': ('Swagger', ('Redirect',)),
            'HTTP/curl.txt': ('HTTP', ('curl',)),
            'Inbox.txt': ('', ('Inbox',)),
        }
        for path, expected in cases.items():
            with self.subTest(path=path):
                self.assertEqual(project_and_tags(path), expected)

    def test_nested_tasks_keep_own_comments_and_status(self):
        parent, child = rows('''<p><ul><li bullet="*">Standalone</li>
            <li bullet="checked-box">Parent</li><li bullet="*">First note</li>
            <ul><li bullet="unchecked-box">Child</li><li bullet="*">Child note</li></ul>
            <li bullet="*">Second note</li></ul><ol start="1"><li>Numbered note</li></ol></p>
            <p><ul><li bullet="*">After blank</li></ul></p>''')
        self.assertEqual((parent.status, parent.parent, parent.comments),
                         ('Done', None, ('First note', 'Second note', 'Numbered note')))
        self.assertEqual((child.status, child.parent, child.comments), ('Open', 0, ('Child note',)))

    def test_project_roots_group_by_the_first_child_and_tag_deeper_pages(self):
        cases = (
            ('Проекты.txt', ('', ())),
            ('Проекты/HTTP.txt', ('HTTP', ())),
            ('Проекты/HTTP/asio_v2/basic_client.txt', ('HTTP', ('asio_v2', 'basic_client'))),
            ('Проекты/Другой_проект/Задачи.txt', ('Другой_проект', ('Задачи',))),
            ('Проекты_архив/HTTP.txt', ('Проекты_архив', ('HTTP',))),
        )
        for filename, expected in cases:
            with self.subTest(filename=filename):
                self.assertEqual(project_and_tags(filename, ['Проекты']), expected)

    def test_nested_project_roots_use_the_closest_container(self):
        self.assertEqual(project_and_tags('Проекты/Работа/HTTP/asio_v2.txt', ['Проекты', 'Проекты/Работа']),
                         ('HTTP', ('asio_v2',)))

    def test_section_tag_changes_do_not_change_task_update_dates(self):
        def rows(heading):
            return from_xml(f'<zim-tree><ul><li bullet="unchecked-box">Before</li></ul>'
                            f'<h level="4">{heading}</h><ul><li bullet="checked-box">After</li></ul>'
                            f'<h level="4">Next</h><ul><li bullet="unchecked-box">Last</li></ul></zim-tree>')

        old = with_updates(None, rows('cron'), 10, first_seen_is_new=True)
        new = with_updates(old, rows('nightly jobs'), 20)
        self.assertEqual([task.section_tags for task in new], [(), ('nightly jobs',), ('Next',)])
        self.assertEqual([task.updated for task in new], [10, 10, 10])

    def test_heading_tags_inherit_ancestors_and_reset_at_each_level(self):
        cases = (
            (None, '', ()),
            (1, 'Work', ('Work',)),
            (2, 'Client', ('Work', 'Client')),
            (4, 'cron', ('Work', 'Client', 'cron')),
            (5, 'Cleanup', ('Work', 'Client', 'cron', 'Cleanup')),
            (4, 'Retries', ('Work', 'Client', 'Retries')),
            (3, 'Monitoring', ('Work', 'Client', 'Monitoring')),
            (3, '= =', ('Work', 'Client')),
            (3, 'a = b', ('Work', 'Client', 'a = b')),
            (2, 'Server', ('Work', 'Server')),
            (1, 'Home', ('Home',)),
        )
        body = []
        for i, (level, heading, _) in enumerate(cases):
            if level is not None:
                body.append(f'<h level="{level}">{heading}</h>')
            body.append(f'<ul><li bullet="unchecked-box">Task {i}</li></ul>')
        self.assertEqual([task.section_tags for task in rows(''.join(body))], [expected for _, _, expected in cases])

    def test_non_list_content_stops_comment_group(self):
        task, = rows('<p><ul><li bullet="checked-box">A</li></ul>prose<ul><li bullet="*">Not a note</li></ul></p>'
                     '<pre>[*] Literal code is not a task</pre>')
        self.assertEqual(task.comments, ())

    def test_dates_are_row_specific_even_after_a_new_task_is_inserted(self):
        original = rows('<p><ul><li bullet="checked-box">Parent</li>'
                        '<ul><li bullet="unchecked-box">Child</li><li bullet="*">Before</li></ul></ul></p>')
        initial = with_updates(None, original, 100)
        self.assertEqual([task.updated for task in initial], [None, None])
        changed = rows('<p><ul><li bullet="checked-box">New</li><li bullet="checked-box">Parent</li>'
                       '<ul><li bullet="unchecked-box">Child</li><li bullet="*">After</li></ul></ul></p>')
        updated = with_updates(initial, changed, 200)
        self.assertEqual([task.updated for task in updated], [200, None, 200])
        self.assertEqual(with_updates(updated, changed, 300), updated)

    def test_duplicate_rows_do_not_borrow_timestamps(self):
        single = rows('<p><ul><li bullet="checked-box">Same</li></ul></p>')
        old = with_updates(None, single, 100, first_seen_is_new=True)
        self.assertEqual(old[0].updated, 100)
        duplicated = with_updates(old, single * 2, 200)
        self.assertEqual([task.updated for task in duplicated], [None, None])

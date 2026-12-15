import assert from 'node:assert/strict';
import test from 'node:test';
import { appendDictation, appendNotesDictation, appendStep, changes, checklist, dayKey, facetIndex, facetSuggestions, facetToken, monthGrid, moveDestinations, priorityLabel, priorityValue, setStep, taskParts, titleParts, visibleTasks } from '../src/model.js';

const tasks = [
  { title: 'Archived', listId: 'work', completed: true, due: '2026-03-08', priority: 1, notes: '' },
  { title: 'Write', listId: 'work', completed: false, due: '2026-03-08', priority: 0, notes: 'Draft the report' },
  { title: 'Prepare', listId: 'home', completed: false, due: '2026-03-08', priority: 2, notes: '' },
  { title: 'Water', listId: 'home', completed: false, due: '2026-02-28', priority: 0, notes: '' },
  { title: 'Buy', listId: 'home', completed: false, due: '', priority: 0, notes: '' },
];
const today = '2026-03-08';
test('dictation appends to an existing draft and respects the title limit', () => {
  assert.equal(appendDictation('Call  ', ' the  office\n today '), 'Call the office today');
  assert.equal(appendDictation('Leave this alone  ', '  '), 'Leave this alone  ');
  assert.throws(() => appendDictation('a'.repeat(500), 'word'), /over 500 characters/);
});
test('dictated notes append separately without modifying checklist markers', () => {
  assert.equal(appendNotesDictation('- [!] Call', ' Try later '), '- [!] Call\nTry later');
  assert.equal(appendNotesDictation('Notes\r\n- [x] Call\r\n', 'Done'), 'Notes\r\n- [x] Call\r\nDone');
  assert.equal(appendNotesDictation('', 'First note'), 'First note');
});
test('date keys use local calendar days', () => assert.equal(dayKey(new Date(2026, 2, 8, 23, 30)), today));
test('Today includes overdue and today, ordered by date then priority', () => {
  assert.deepEqual(visibleTasks(tasks, 'today', '', today).map(t => t.title), ['Water', 'Prepare', 'Write']);
});
test('list and completed views are distinct, and search also matches notes', () => {
  assert.deepEqual(visibleTasks(tasks, 'work', ' REPORT ', today).map(t => t.title), ['Write']);
  assert.deepEqual(visibleTasks(tasks, 'complete', '', today).map(t => t.title), ['Archived']);
});
test('changing a title sends no dates, status, or metadata', () => {
  const task = { ...tasks[1], rrule: 'FREQ=WEEKLY', alarms: [30] };
  assert.deepEqual(changes(task, { ...task, title: 'New', alarms: [] }), { title: 'New' });
  assert.deepEqual(changes(task, task), {});
});
test('field changes exclude list moves, and move destinations exclude other accounts and read-only lists', () => {
  const task = { ...tasks[1], syncedTags: ['Office'] };
  assert.deepEqual(changes(task, { ...task, listId: 'home' }), {});
  const lists = [
    { id: 'work', accountKey: 'one', writable: true }, { id: 'home', accountKey: 'one', writable: true },
    { id: 'team', accountKey: 'one', writable: false }, { id: 'other', accountKey: 'two', writable: true },
  ];
  assert.deepEqual(moveDestinations(lists, 'work').map(l => l.id), ['work', 'home']);
  assert.deepEqual(moveDestinations(lists, 'team'), []);
});
test('CalDAV priorities are grouped by letter without rewriting an unchanged value', () => {
  assert.deepEqual(Array.from({ length: 10 }, (_, n) => priorityLabel(n)), ['None', 'A', 'A', 'A', 'A', 'B', 'C', 'C', 'C', 'C']);
  assert.equal(priorityValue(3, 1), 3);
  assert.equal(priorityValue(3, 5), 5);
  assert.equal(priorityValue(6, 0), 0);
});
test('todo-style tokens are deduplicated and are not matched inside words', () => {
  const task = { title: 'Send a+b to me@example.org +Work @büro +work', completed: false };
  assert.deepEqual(titleParts(task.title), {
    text: 'Send a+b to me@example.org',
    facets: [{ key: '+work', prefix: '+', name: 'Work' }, { key: '@büro', prefix: '@', name: 'büro' }],
  });
  assert.deepEqual(facetIndex([task, { ...task, completed: true }]).map(f => f.count), [1, 1]);
});
test('synced category names support spaces and deduplicate matching title tags', () => {
  const task = { title: 'Send report @office +Launch', syncedTags: ['Office', 'office', 'Needs review'], completed: false };
  assert.equal(taskParts(task).text, 'Send report');
  const labels = facetIndex([task]);
  assert.deepEqual(labels.map(({ key, count, synced }) => [key, count, synced]), [
    ['+launch', 1, false], ['@needs review', 1, true], ['@office', 1, true],
  ]);
  assert.equal(taskParts(task).facets.find(f => f.key === '@office').name, 'Office');
});
test('autocomplete matches a partial marker at the caret and supports multiword tags', () => {
  const facets = facetIndex([{ title: 'Send report +Launch', syncedTags: ['Needs review'], completed: false }]);
  assert.equal(facetSuggestions('Email me@ne', 11, facets), null);
  assert.deepEqual(facetSuggestions('Send +Launc later', 8, facets), { start: 5, end: 11, choices: [facets[0]] });
  const result = facetSuggestions('Send @ne', 8, facets);
  assert.equal(facetToken(result.choices[0]), '@{Needs review}');
  assert.equal(titleParts('Send @{Needs review}').facets[0].key, '@needs review');
});
test('calendar grids start on Monday and include leap day', () => {
  const grid = monthGrid('2028-02');
  assert.equal(grid[0].key, '2028-01-31');
  assert.equal(grid.filter(d => !d.outside).length, 29);
  assert.equal(grid[29].key, '2028-02-29');
  assert.equal(grid.length % 7, 0);
});
test('description checklists change only the requested marker and preserve the original newlines', () => {
  const notes = 'A normal note\r\n\r\n  * [X] First  \r\n- [ ] Second';
  assert.deepEqual(checklist(notes).map(s => [s.index, s.state]), [[2, 'x'], [3, ' ']]);
  assert.equal(setStep(notes, 3, '!'), notes.replace('[ ] Second', '[!] Second'));
  assert.equal(setStep(notes, 0, 'x'), notes);
  assert.equal(appendStep(notes, ' Last '), `${notes}\r\n- [ ] Last`);
});

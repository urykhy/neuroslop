# Task Table — v1 plan

## Scope

A read-only GTK table for a Zim notebook. The wiki pages remain the source of
truth. The table can find tasks, display their comments, and jump to their
source. It does not edit pages, toggle checkboxes, or require the built-in Task
List plugin to be enabled.

## Task extraction

Use the Zim wiki parser for list structure and inline formatting, and retain a
source location for navigation. The 24 pages under `examples/` contain 353
checkbox list items: 194 done, 138 open, and 21 cancelled.

- Every checkbox is a row: `[ ]` open, `[*]` done, and `[x]` cancelled. Keep
  Zim's migration markers distinct if they occur. An indented checkbox is a
  subtask of the nearest enclosing checkbox. A subtask's own status is retained
  even if its parent is done.
- A plain or numbered list item immediately following a task in the same list
  block is a comment, including at the same indentation. Use the nearest task
  at that indentation or above it. More deeply nested bullets within a comment
  keep their indentation. A new task at the same or shallower indentation
  ends the previous task's comment group. A blank line, heading, or non-list
  block ends the group. Bullets before a task aren't attached to it.
- Verify same-level comments against `CPP/Swagger/Redirect.txt`, nested
  checkbox and comment ownership against `CPP/Swagger/ServiceDiscovery.txt`,
  and standalone bullets and fenced content against `CPP/Swagger/Сжатие.txt`.
  Also test Unicode names, numbering, and checkbox-like text in code blocks.

## Projects and tags

- Treat the first folder as a category and the second as the project. Each
  deeper folder and the filename stem contribute one tag, with underscores
  preserved. `CPP/HTTP/asio_v2/basic_client.txt` → project `HTTP`, tags
  `asio_v2` and `basic_client`; `CPP/Swagger/Redirect.txt` → project `Swagger`,
  tag `Redirect`. With only one folder use it as the project; a root-level
  page has no project. The full page path is searchable and used for navigation.
- Configured project roots in Zim's Notebook Properties take precedence. The
  first component below the nearest root is the project, and deeper components
  supply the tags. The root page itself is not a project. With roots set, index
  and show only the roots and their descendants, retaining old snapshots
  outside the selected scope for later use.

## Row updated date

Zim's examples have page creation dates, but no per-row change history. On
first indexing, leave **Updated** blank for existing tasks. After that, persist
per-notebook snapshots outside the wiki pages. On a saved page change, compare
each row's title, checkbox status, and own comments with its previous snapshot.
Timestamp rows that are newly added or changed; don't timestamp a parent merely
because a subtask changed. Editing unrelated prose or inserting lines above a
task must not change its date.

Match unchanged rows by their wiki content, not their line number. Stamp new
or changed content when it is first observed. For indistinguishable duplicates,
do not borrow an old timestamp when the correspondence is ambiguous. Preserve
history for page renames or moves Zim reports. The date represents when a saved
change was observed; it cannot reconstruct edits that happened before tracking.

## Table and filters

Open **Task Table** in a separate window. Show Star, Project, Tags, Task,
Status, Updated, and Comments. Use one search for tasks, comments, and pages,
plus sortable headers and a filter row aligned
with the columns, with dropdowns for status, project, and tags. Keep subtasks
under their parent in the default view, and show a matching subtask even when
its parent does not match the filter. Summarize long comments in the column and
make their full text available on selection. Double-click or Enter opens the
source at the task.

## Implementation order

1. Extract rows and source locations and verify the rules against the samples.
2. Implement snapshot matching and test that unrelated edits, line movements,
   and child edits don't update the wrong rows.
3. Build the GTK table, filters, and source navigation. Index the notebook in
   the background or in batches; refresh affected pages after save, move, or
   delete without reparsing the entire notebook on each change.
4. Run unit tests and a Zim 0.76.3 GTK smoke test in a throwaway notebook. Verify
   that using the table leaves the wiki pages unchanged.

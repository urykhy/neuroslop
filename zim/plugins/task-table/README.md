# Task Table for Zim

A sortable view of notebook checkboxes with editable priorities for Zim 0.76.3. It needs no
build or extra runtime beyond Zim and GTK.

```sh
sh install.sh task-table
```

Restart Zim, enable **Task Table** in **Edit → Preferences → Plugins**, then
choose **View → Task Table**.

- Use one case-insensitive search field for task titles, comments, and page names.
  Results update after a short typing pause; press **Enter** to apply immediately.
  The filter row above the grid also offers priority, project, status, tag, and date filters. The
  Tags field matches and suggests tags case-insensitively. Separate tags with commas
  (for example `basic_client, cron`) to require a match for every entry. Filters combine,
  and **Clear Filters** resets them. Resize columns or scroll sideways and the
  controls stay aligned with the cells.
- Task Table remembers its window size, position, column widths, sort order,
  and active filters for each notebook. On Wayland, window placement is
  controlled by the compositor. Use the magnifying-glass menu in its toolbar to
  save the current filters by name, reopen a saved search, or remove one.
  The **Task Table** icon in Zim's main toolbar or header bar also opens saved
  searches directly, even when the Task Table window is closed.
  **Open Task Table** returns to the regular view with the Tags filter cleared,
  without reapplying a saved search.
- Click a task's star cell or select a task and press **Space** to toggle its
  star. Starred tasks show a yellow star with a dark outline, even on a
  highlighted row. Open **Starred Tasks** from the same menu to see your stars. Stars and
  saved searches are stored locally; they never modify the wiki pages.
- Click a **Priority** cell to set **A**, **B**, **C**, or **No priority** (default).
  With the grid focused, press **A**, **B**, **C**, or **0** to clear. These edits
  immediately save the wiki page through Zim. A plain suffix such as `(A)` in
  `[ ] Review changes (A)` is shown in the Priority column instead of the title.
  Save pending edits in Zim first. If the page changed externally, refresh before editing.
- Click the **Priority** header to sort within each group of siblings, with blanks
  last. Check one or more priorities in the filter above it, including **No priority**
  for blank cells. Uncheck all to show every priority. Saved searches remember these choices.
- Checkboxes are tasks; indented checkboxes are subtasks. Adjacent plain or
  numbered bullets are comments, including bullets at the task's indentation.
  Select a row to read full comments, or double-click to open the source page
  and highlight the task line for one second.
- `CPP/HTTP/asio_v2/basic_client.txt` has project `HTTP` and tags `asio_v2`
  and `basic_client`. The first folder is a category; the second is the project.
  Each deeper folder and the filename stem supplies one tag. With one folder,
  use it as the project; root pages have no project.
- Every wiki heading adds its text as a tag for subsequent tasks and subtasks
  in its section. A deeper heading adds another tag; a heading at the same
  or a higher level replaces tags at its own level and clears deeper ones.
  A heading made only of `=` signs does not add a tag. Path-derived tags
  remain unchanged.
- To override that rule, open **File → Properties → Task Table** and enter
  comma-separated Zim page names in **Project roots**. You can
  also reach this from **Edit → Preferences → Plugins → Task Table → Properties**.
  Each immediate child of a configured root is a project, and deeper names
  supply tags. For example, with root `Проекты`, the page
  `Проекты:HTTP:asio v2:basic client` has project `HTTP` and tags `asio_v2`
  and `basic_client`. Tasks on `Проекты` itself have no project or tags.
  The nearest root wins when roots overlap. Only configured roots and their
  subpages are indexed and shown. Leave **Project roots** blank to index the
  whole notebook and use the automatic grouping rule.
- **Updated** tracks a task's own saved wiki changes, including its status,
  title, priority, and comments. Existing rows start without a date; the plugin cannot
  recover prior row history from wiki files. Ambiguous identical rows may have
  blank dates rather than inherit another row's timestamp.

Only priority edits write to wiki pages. Timestamp snapshots live in a
per-notebook database under `${XDG_DATA_HOME:-$HOME/.local/share}/zim/task-table`.
Task Table scans saved Zim pages, including pages Zim hasn't indexed yet, and
follows Zim's background updates. Use **Refresh** to rescan the notebook.
Plain text attachments and unsaved edits are not included. If Task Table
reports unreadable files, hover over the status line to see their paths.

See [PLAN.md](PLAN.md) for parsing and tracking rules. Run `sh test.sh task-table`
for the model tests or `sh test.sh task-table --gtk` for the installed-plugin
smoke test against Zim with pages generated in a temporary notebook.

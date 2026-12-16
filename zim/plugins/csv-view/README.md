# CSV Table / Chart for Zim

```sh
sh install.sh csv-view
```

Restart Zim 0.76.3, enable **CSV Table / Chart** under **Edit → Preferences →
Plugins**, then choose **Insert → CSV Table / Chart**. On Debian, the GTK SVG
loader is provided by `librsvg2-common`. There is no network use or build step.

- Select a file and confirm the import options. The live chart preview shows
  changes to the chart type, axes, and selected series before you apply them.
  The plugin copies the file
  into the page's attachments. Right-click the block and choose **Replace CSV…**
  to change that copy without
  recreating the block. The original file is never edited or watched; edits to
  the **attached copy** automatically reload in the page.
- **Table** shows a read-only, sortable grid. Type to filter across columns.
  Click the same header to cycle through ascending, descending, and the original CSV order.
  Table and Chart keep the same block height so switching views doesn't move the page.
  Auto sizing keeps headers visible when they fit with a little horizontal scrolling.
  Drag a header divider to save a custom width for that CSV on this installation, or
  right-click the table and choose **Reset Column Widths** to return to auto sizing.
- **Chart** supports line, scatter, and bar charts. Right-click and open **CSV Settings…** to choose
  an X column and up to eight numeric Y series. Colors are assigned automatically.
  X supports numbers, categories, and ISO dates or timestamps (for example
  `2026-04-15` or `2026-04-15T12:30:00Z`). Missing or invalid points are skipped.
  The chart has vertical grid lines and a horizontal grid anchored at zero.
  Move the pointer anywhere in the plot to see the nearest row's X value and
  every selected Y value. A vertical guide marks the inspected row.
- Comma, semicolon, and tab separators are detected automatically; choose one
  manually if needed. The first row is a heading by default. Import settings
  support UTF-8 (including a BOM), Windows-1252, and decimal commas.
- The saved block remembers its selected view and chart settings. New blocks
  start in the last view used in the notebook. HTML export
  includes the selected view as an HTML table or inline SVG, with no external
  chart libraries. Table filters are for browsing and do not limit export.

Files are limited to 5 MiB, 10,000 data rows, and 64 columns. A chart draws up
to 1,000 evenly spaced points per series. Run `sh test.sh csv-view` for unit
tests or `sh test.sh csv-view --gtk` for the installed-plugin smoke test.

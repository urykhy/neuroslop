# Mermaid (Offline) for Zim

Shows a saved PNG inline and provides a separate source editor with live preview.
The bundled Mermaid renderer runs in WebKitGTK without Docker or `mmdc`.
See the [project setup](../../README.md) for system dependencies, then run these
commands from the repository root:

```sh
npm run build:mermaid
sh install.sh mermaid
```

Restart Zim, disable its built-in Mermaid Diagram Editor, and enable
**Mermaid (Offline)** under **Edit → Preferences → Plugins**. Both plugins register
the same diagram type so existing Mermaid page attachments remain editable.

## Use it

1. Choose **Insert → Mermaid Diagram**. Edit the source on the left; a preview
   appears on the right after a short pause in typing.
2. Click **Insert Diagram**. To reopen it, double-click the preview or right-click
   and choose **Edit Diagram…**. **Save** (`Ctrl+S`) uses the latest valid preview
   and refreshes the PNG in Zim. If the source is invalid, the editor shows the
   error (hover for details), retains the last valid preview, and disables Save.
3. Keep the `.mmd` source and the `.png` preview together in the page’s attachments.
   Zim shows the saved PNG without starting the renderer. To replace a missing PNG,
   reopen the diagram and save it again.

The source editor highlights Mermaid keywords, arrows, strings, comments, and
directives. **Ctrl+]** indents selected lines by four spaces; **Ctrl+[** outdents
them. With no selection, they act on the current line. To try automatic formatting
externally, `mermaid-formatter` provides a `mermaidfmt` CLI; review its output
before replacing the source, particularly for indentation-sensitive diagrams.

The cache at `${XDG_CACHE_HOME:-$HOME/.cache}/zim/mermaid-zim` is separate from the
notebook and safe to delete. It keeps up to 64 PNGs or 32 MiB, keyed by source and
renderer build. PNGs have a maximum side of 2,000 pixels. PNG export uses SVG text
labels; diagrams requiring embedded HTML or remote assets are not supported.

## Develop and test

- `mermaid_zim/` — Zim plugin, editor window, render cache, and attachment storage
- `frontend/` — offline Mermaid renderer and PNG export
- `tests/` — storage/cache unit tests and Zim/GTK smoke test

From the repository root, run `sh test.sh mermaid` for the unit tests or
`sh test.sh mermaid --gtk` to also test the installed plugin and offline editor.

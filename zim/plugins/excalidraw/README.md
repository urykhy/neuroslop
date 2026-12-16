# Excalidraw for Zim

Shows a saved PNG inline and opens a separate Excalidraw editor on demand.
The React editor and fonts are bundled locally. See the [project setup](../../README.md)
for system dependencies, then run these commands from the repository root:

```sh
npm run build:excalidraw
sh install.sh excalidraw
```

Restart Zim and enable **Excalidraw** under **Edit → Preferences → Plugins**.

## Use it

1. Choose **Insert → Excalidraw Drawing** on an editable page.
2. Draw and click **Insert Drawing**. Canceling before insertion leaves no files.
3. Right-click the preview and choose **Edit Drawing…**, or double-click it.
   **Save** (`Ctrl+S`) rewrites the drawing and refreshes the preview without
   closing the editor. Closing with unsaved edits asks whether to discard them.

Keep both the `.excalidraw` source and the `.png` preview in the page’s attachments
when backing up the notebook. If the PNG is missing, open the drawing and save it
again. Removing the preview from the page does not delete the attachments.
Importing existing drawing files, collaboration, and online library browsing are
not supported.

## Develop and test

- `excalidraw_zim/` — Zim plugin, editor window, attachment storage
- `frontend/` — React editor and WebKit message bridge
- `tests/` — storage unit tests and Zim/GTK smoke test

From the repository root, run `sh test.sh excalidraw` for the unit tests or
`sh test.sh excalidraw --gtk` to also test the installed plugin and offline editor.

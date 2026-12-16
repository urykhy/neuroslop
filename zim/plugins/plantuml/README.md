# PlantUML for Zim

Edit self-contained PlantUML diagrams in a separate GTK window with a live PNG
preview. The plugin runs Debian's PlantUML in the background. No browser,
WebKitGTK, Node.js, Docker, or rendering server is needed.

## Install on Debian 13

From the repository root:

```sh
sudo apt install zim plantuml graphviz
sh install.sh plantuml
```

Restart Zim and enable **PlantUML** under **Edit → Preferences → Plugins**.

## Use it

1. Choose **Insert → PlantUML Diagram**. Edit the source on the left; a preview
   appears on the right after a short pause. A new source can take a moment to
   render while Java starts. Repeated source uses the cached PNG.
2. Click **Insert Diagram**. To reopen the editor, double-click the preview or
   right-click and choose **Edit Diagram…**. **Save** (`Ctrl+S`) reuses the latest
   successful render. If the source is invalid, the last good preview stays
   visible and Save is disabled until the source renders successfully.
3. Keep the `.puml` and `.png` files together in the page’s attachments. Zim
   displays the saved PNG without starting PlantUML. To replace a missing PNG,
   reopen the diagram and save it again.

The source editor highlights PlantUML keywords, arrows, strings, comments, and
directives. **Ctrl+]** indents selected lines by four spaces; **Ctrl+[** outdents
them. With no selection, they act on the current line.

There is no diagram-type allowlist: the plugin accepts the diagram types that
the installed PlantUML can render to PNG, including non-UML types. Debian 13
ships `1.2020.2`, so newer syntax and types (such as `@startjson`) are not
available from that package. Each Zim object stores one diagram block and shows
the first page of a multipage diagram. Includes, imports, and external images
are intentionally unsupported; use self-contained source you trust.

The cache at `${XDG_CACHE_HOME:-$HOME/.cache}/zim/plantuml-zim` is separate from
notebook attachments and safe to delete. It keeps up to 64 PNGs or 32 MiB.

## Develop and test

- `plantuml_zim/` — Zim plugin, editor, subprocess renderer, and storage
- `tests/` — unit tests, real CLI samples, and Zim/GTK smoke test

From the repository root:

```sh
sh test.sh plantuml
sh test.sh plantuml --gtk
PYTHONPATH=plugins/plantuml/plantuml_zim /usr/bin/python3 plugins/plantuml/tests/check_cli.py
```

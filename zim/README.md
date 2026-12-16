# Offline plugins for Zim

Independently installable plugins for **Debian 13 and Zim 0.76.3**:

| Plugin | Build | Install |
| --- | --- | --- |
| [Excalidraw](plugins/excalidraw/README.md) | `npm run build:excalidraw` | `sh install.sh excalidraw` |
| [Mermaid (Offline)](plugins/mermaid/README.md) | `npm run build:mermaid` | `sh install.sh mermaid` |
| [PlantUML](plugins/plantuml/README.md) | None; uses Debian's `plantuml` and `graphviz` packages | `sh install.sh plantuml` |
| [Reorderable Bookmarks](plugins/bookmarks/README.md) | None; uses Zim and GTK | `sh install.sh bookmarks` |
| [Task Table](plugins/task-table/README.md) | None; uses Zim and GTK | `sh install.sh task-table` |
| [Calculator](plugins/calculator/README.md) | None; uses Zim and GTK | `sh install.sh calculator` |
| [CSV Table / Chart](plugins/csv-view/README.md) | None; uses Zim, GTK, and its SVG loader | `sh install.sh csv-view` |

Each directory under [`plugins/`](plugins/) owns its Python package, documentation,
and `tests/`. The plugins that use WebKit also own their `frontend/` sources and
build configuration. The repository root contains the shared npm workspace
lockfile and commands for building, installing, and testing the plugins.

## Set up

For Excalidraw and Mermaid:

```sh
sudo apt install zim gir1.2-webkit2-4.1 nodejs npm
npm ci
```

Build and install the plugin you want using the table above. `npm run build:all`
builds both WebKit bundles; `npm run build` remains an alias for Excalidraw.
Node.js (20+) and npm are build-time dependencies only. PlantUML does not require
npm or WebKitGTK; install it with `sudo apt install zim plantuml graphviz` and the
install command above. The diagram plugins render locally without a server or Docker.
Reorderable Bookmarks and Task Table need only Zim, with no build step.

The installer copies the selected package to
`${XDG_DATA_HOME:-$HOME/.local/share}/zim/plugins/`. Restart Zim and enable it
under **Edit → Preferences → Plugins**. See the Mermaid instructions before
enabling it alongside Zim's built-in plugins.

## Tests

```sh
sh test.sh excalidraw          # Excalidraw unit tests only
sh test.sh mermaid             # Mermaid unit tests only
sh test.sh plantuml            # PlantUML unit tests only
sh test.sh bookmarks           # Bookmarks unit tests only
sh test.sh task-table          # Task Table unit tests only
sh test.sh calculator          # Calculator unit tests only
sh test.sh csv-view            # CSV unit tests only
sh test.sh all                 # All unit suites (also the default)
sh test.sh all --gtk           # Unit tests and all GTK smoke tests
```

For `--gtk`, install `xvfb` and `xauth`, plus the selected plugin's runtime
dependencies. Build the WebKit bundles if testing Excalidraw or Mermaid.
The Bookmarks smoke test also uses `libxtst6` to send native drag events.
Each smoke test installs only its own plugin into a temporary XDG profile and
uses a throwaway Zim notebook. It does not modify your regular Zim installation.

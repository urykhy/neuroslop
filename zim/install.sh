#!/bin/sh
set -eu
cd "$(dirname "$0")"

name=${1:-excalidraw}
case "$name" in
    excalidraw) label=Excalidraw; web=1 ;;
    mermaid) label='Mermaid (Offline)'; web=1 ;;
    plantuml) label=PlantUML; web=0 ;;
    bookmarks) label='Reorderable Bookmarks'; web=0 ;;
    task-table) label='Task Table'; web=0 ;;
    calculator) label='Calculator'; web=0 ;;
    csv-view) label='CSV Table / Chart'; web=0 ;;
    *) echo 'Usage: sh install.sh [excalidraw|mermaid|plantuml|bookmarks|task-table|calculator|csv-view]' >&2; exit 2 ;;
esac

plugin="$(printf '%s' "$name" | tr '-' '_')_zim"
source_dir="plugins/$name/$plugin"
if [ "$web" = 1 ] && [ ! -f "$source_dir/web/index.html" ]; then
    echo "Build the offline editor first: npm ci && npm run build:$name" >&2
    exit 1
fi

dest="${XDG_DATA_HOME:-$HOME/.local/share}/zim/plugins/$plugin"
mkdir -p "$dest"
cp "$source_dir/"*.py "$dest/"
case "$name" in
    mermaid|plantuml) cp plugins/shared/diagram_source.py "$dest/" ;;
esac
if [ "$web" = 1 ]; then
    mkdir -p "$dest/web"
    cp -R "$source_dir/web/." "$dest/web/"
fi
printf 'Installed %s in %s\nRestart Zim and enable %s in Edit → Preferences → Plugins.\n' "$label" "$dest" "$label"

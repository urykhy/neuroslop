#!/bin/sh
set -eu
cd "$(dirname "$0")"

usage() {
    echo 'Usage: sh test.sh [all|excalidraw|mermaid|plantuml|bookmarks|task-table|calculator|csv-view] [--gtk]' >&2
    exit 2
}

selection=${1:-all}
mode=${2:-unit}
case "$selection" in all|excalidraw|mermaid|plantuml|bookmarks|task-table|calculator|csv-view) ;; *) usage ;; esac
case "$mode" in unit|--gtk) ;; *) usage ;; esac
[ "$#" -le 2 ] || usage

run_tests() (
    name=$1
    plugin_dir="$PWD/plugins/$name"
    package="$(printf '%s' "$name" | tr '-' '_')_zim"
    printf '\n=== %s ===\n' "$name"
    # Test pure Python modules without loading the GTK plugin entry point.
    PYTHONPATH="$plugin_dir/$package${PYTHONPATH:+:$PYTHONPATH}" \
        /usr/bin/python3 -m unittest discover -s "$plugin_dir/tests" -v
    if [ "$mode" = --gtk ]; then
        profile=$(mktemp -d)
        trap 'rm -rf "$profile"' EXIT
        export XDG_DATA_HOME="$profile/data" XDG_CONFIG_HOME="$profile/config"
        export XDG_CACHE_HOME="$profile/cache"
        sh install.sh "$name"
        xvfb-run -a /usr/bin/python3 "$plugin_dir/tests/smoke_gtk.py"
    fi
)

if [ "$selection" = all ]; then
    run_tests excalidraw
    run_tests mermaid
    run_tests plantuml
    run_tests bookmarks
    run_tests task-table
    run_tests calculator
    run_tests csv-view
else
    run_tests "$selection"
fi

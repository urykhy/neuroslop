#!/bin/bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
output=${OUTPUT_DIR:-"$root/dist"}
appimagetool=${APPIMAGETOOL:-appimagetool}
python=/usr/bin/python3.13

for tool in npm uv convert "$appimagetool"; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        printf 'Missing build tool: %s\n' "$tool" >&2
        exit 1
    fi
done
if [[ ! -x "$python" ]]; then
    printf 'Build with Debian Python 3.13 (%s).\n' "$python" >&2
    exit 1
fi
arch=$(uname -m)
case "$arch" in
    x86_64|aarch64) ;;
    *) printf 'Unsupported AppImage architecture: %s\n' "$arch" >&2; exit 1 ;;
esac
version=$("$python" -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1], "rb"))["project"]["version"])' "$root/pyproject.toml")
name="Mailbox-$version-$arch.AppImage"

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
appdir="$work/Mailbox.AppDir"
app="$appdir/usr/share/mailbox"
site="$appdir/usr/lib/mailbox-python"
frontend="$work/frontend"
mkdir -p -- "$app/mailui" "$app/ui/dist" "$site" "$frontend"

# Build from a clean source tree: never copy the checkout, .env, config, or a venv.
install -m 644 -- "$root/ui/"{index.html,package.json,package-lock.json,vite.config.js} "$frontend/"
cp -rf -- "$root/ui/src" "$frontend/"
npm --prefix "$frontend" ci --no-audit --no-fund
npm --prefix "$frontend" run build
cp -rf -- "$frontend/dist/." "$app/ui/dist/"

(cd -- "$root" && uv export --quiet --locked --no-dev --no-emit-project --format requirements-txt -o "$work/requirements.txt")
uv pip install --python "$python" --target "$site" --no-deps --require-hashes -r "$work/requirements.txt"
# The package uses modules, not generated console scripts with build-machine shebangs.
rm -rf -- "$site/bin"
install -m 644 -- "$root/main.py" "$root/config.example.yaml" "$app/"
install -m 644 -- "$root"/mailui/*.py "$app/mailui/"
install -m 755 -- "$root/packaging/appimage/AppRun" "$appdir/AppRun"
install -m 644 -- "$root/packaging/appimage/mailbox.desktop" "$appdir/"
convert -background none "$root/packaging/appimage/mailbox.svg" "$appdir/mailbox.png"
ln -s -- mailbox.png "$appdir/.DirIcon"

# Also works in builders without FUSE when appimagetool itself is an AppImage.
APPIMAGE_EXTRACT_AND_RUN=1 ARCH="$arch" "$appimagetool" --no-appstream "$appdir" "$work/$name"
mkdir -p -- "$output"
install -m 755 -- "$work/$name" "$output/$name"
printf 'Built %s\n' "$output/$name"

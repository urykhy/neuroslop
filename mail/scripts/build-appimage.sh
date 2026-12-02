#!/bin/bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
output=${OUTPUT_DIR:-"$root/dist"}
appimagetool=${APPIMAGETOOL:-appimagetool}
poppler_data=${POPPLER_DATA_DIR:-/usr/share/poppler}
poppler_headers=${POPPLER_INCLUDE_DIR:-/usr/include/poppler}
tessdata=/usr/share/tesseract-ocr/5/tessdata
fonts=/usr/share/fonts/truetype/dejavu

for tool in npm uv convert g++ ldd patchelf "$appimagetool"; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        printf 'Missing build tool: %s\n' "$tool" >&2
        exit 1
    fi
done
for path in /usr/bin/{pdfinfo,pdftotext,pdftoppm,tesseract} "$poppler_data/cMap" "$poppler_headers/GlobalParams.h" \
    "$tessdata/"{eng,rus,osd}.traineddata "$fonts/DejaVuSans.ttf"; do
    if [[ ! -e "$path" ]]; then printf 'Missing build input: %s\n' "$path" >&2; exit 1; fi
done
arch=$(uname -m)
case "$arch" in
    x86_64|aarch64) ;;
    *) printf 'Unsupported AppImage architecture: %s\n' "$arch" >&2; exit 1 ;;
esac
python_version=$(< "$root/.python-version")
uv python install --no-bin "$python_version"
python=$(uv python find --managed-python --no-project "$python_version")
version=$("$python" -c 'import sys,tomllib; print(tomllib.load(open(sys.argv[1], "rb"))["project"]["version"])' "$root/pyproject.toml")
name="Mailbox-$version-$arch.AppImage"

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
appdir="$work/Mailbox.AppDir"
app="$appdir/usr/share/mailbox"
site="$appdir/usr/python/lib/python$python_version/site-packages"
native="$appdir/usr/lib/mailbox-native"
frontend="$work/frontend"
mkdir -p -- "$app/mailui" "$app/ui/dist" "$frontend" "$native" \
    "$appdir/usr/bin" "$appdir/usr/libexec" "$appdir/usr/python" "$appdir/usr/share/fontconfig/fonts"

# Keep the standalone interpreter and stdlib together, without relying on system Python.
cp -rf -- "$(dirname -- "$python")/../." "$appdir/usr/python/"

# Build from a clean source tree: never copy the checkout, .env, config, or a venv.
install -m 644 -- "$root/ui/"{index.html,package.json,package-lock.json,vite.config.js} "$frontend/"
cp -rf -- "$root/ui/src" "$frontend/"
npm --prefix "$frontend" ci --no-audit --no-fund
npm --prefix "$frontend" run build
cp -rf -- "$frontend/dist/." "$app/ui/dist/"

(cd -- "$root" && uv export --quiet --locked --no-dev --no-emit-project --format requirements-txt -o "$work/requirements.txt")
# Install into a clean target, then merge into the interpreter's own site-packages.
uv pip install --python "$python" --target "$work/site" --no-deps --only-binary :all: --require-hashes -r "$work/requirements.txt"
# The package uses modules, not generated console scripts with build-machine shebangs.
rm -rf -- "$work/site/bin"
cp -rf -- "$work/site/." "$site/"
install -m 644 -- "$root/main.py" "$root/config.example.yaml" "$app/"
install -m 644 -- "$root"/mailui/*.py "$app/mailui/"
install -m 755 -- "$root/packaging/appimage/AppRun" "$appdir/AppRun"
install -m 644 -- "$root/packaging/appimage/mailbox.desktop" "$appdir/"

# Copy the transitive ELF dependencies of the native tools, except for glibc and its loader.
# Scope this library path to just the helpers; the host browser must keep its own libraries.
pack_libraries() {
    local dependencies soname library
    dependencies=$(LC_ALL=C ldd "$@")
    if grep -q 'not found' <<< "$dependencies"; then printf '%s\n' "$dependencies" >&2; exit 1; fi
    while read -r soname library; do
        case "$soname" in
            ld-linux*|libc.so.*|libm.so.*|libmvec.so.*|libpthread.so.*|libdl.so.*|librt.so.*|libresolv.so.*|libutil.so.*) continue ;;
        esac
        install -m 644 -- "$library" "$native/$soname"
    done < <(awk '$2 == "=>" && $3 ~ /^\// {print $1, $3}' <<< "$dependencies" | sort -u)
}
tools=(pdfinfo pdftotext pdftoppm tesseract)
libs=()
for tool in "${tools[@]}"; do
    install -m 755 -- "/usr/bin/$tool" "$appdir/usr/libexec/$tool"
    ln -s -- mailbox-tool "$appdir/usr/bin/$tool"
    libs+=("/usr/bin/$tool")
done
# NSS uses these modules via dlopen rather than DT_NEEDED.
nss=$(LC_ALL=C ldd /usr/bin/pdfinfo | awk '$1 == "libnss3.so" {print $3}')
nss_dir=$(dirname -- "$nss")
for module in libnssckbi.so libsoftokn3.so libfreebl3.so libfreeblpriv3.so; do
    install -m 644 -- "$nss_dir/$module" "$native/"
    libs+=("$nss_dir/$module")
done
pack_libraries "${libs[@]}"

# Debian Poppler hard-codes /usr/share/poppler. Set the bundled CMap path before main().
poppler=("$native"/libpoppler.so.*)
g++ -std=c++20 -shared -fPIC -Wl,-z,defs -I"$poppler_headers" -o "$native/libmailbox-poppler-data.so" \
    "$root/packaging/appimage/poppler-data.cc" "${poppler[@]}"
for tool in pdfinfo pdftotext pdftoppm; do
    patchelf --add-needed libmailbox-poppler-data.so "$appdir/usr/libexec/$tool"
done
install -m 755 -- "$root/packaging/appimage/mailbox-tool" "$appdir/usr/bin/"
install -m 644 -- "$root/packaging/appimage/fonts.conf" "$appdir/usr/share/fontconfig/"
install -m 644 -- "$fonts/"DejaVu*.ttf "$appdir/usr/share/fontconfig/fonts/"
cp -rf -- "$poppler_data" "$appdir/usr/share/poppler"
mkdir -p -- "$appdir/usr/share/tessdata"
install -m 644 -- "$tessdata/"*.traineddata "$appdir/usr/share/tessdata/"
# Include public roots, not any private CA certificates installed on the build machine.
awk '1' /usr/share/ca-certificates/mozilla/*.crt > "$appdir/usr/share/ca-certificates.crt"

"$appdir/AppRun" --headless --help >/dev/null
for tool in pdfinfo pdftotext pdftoppm; do
    "$appdir/usr/bin/$tool" -v >/dev/null 2>&1
done
"$appdir/usr/bin/tesseract" --list-langs

convert -background none "$root/packaging/appimage/mailbox.svg" "$appdir/mailbox.png"
ln -s -- mailbox.png "$appdir/.DirIcon"

# Also works in builders without FUSE when appimagetool itself is an AppImage.
APPIMAGE_EXTRACT_AND_RUN=1 ARCH="$arch" "$appimagetool" --no-appstream "$appdir" "$work/$name"
mkdir -p -- "$output"
install -m 755 -- "$work/$name" "$output/$name"
(cd -- "$output" && sha256sum -- "$name" > "$name.sha256")
printf 'Built %s\n' "$output/$name"

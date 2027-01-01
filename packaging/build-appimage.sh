#!/usr/bin/env bash
# Build dist/EnergyGuardian-x86_64.AppImage for Linux x86_64.
#
# The AppImage bundles the project Python package, psutil, GTK4/libadwaita shared
# libraries (plus transitive dependencies) and GI typelibs. It uses the host
# Python 3 interpreter and PyGObject, so it requires an ABI-compatible host
# (tested on GTK 4.24 / libadwaita 1.10). Host GSettings schemas from
# /usr/share/glib-2.0/schemas remain available via XDG_DATA_DIRS.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APPDIR="$ROOT/AppDir"
DIST="$ROOT/dist"
OUTPUT="$DIST/EnergyGuardian-x86_64.AppImage"
TOOL_DIR="/tmp/opencode"
TOOL="$TOOL_DIR/appimagetool-x86_64.AppImage"
TOOL_URL="https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage"
APP_ID="io.github.vashuus.GuardiaEnergia"
PYTHON_BIN="${PYTHON:-/usr/bin/python3}"

die() { echo "ERROR: $*" >&2; exit 1; }
info() { echo "==> $*"; }

command -v ldd >/dev/null 2>&1 || die "ldd is required to bundle shared libraries"
command -v mksquashfs >/dev/null 2>&1 || die "mksquashfs is required by appimagetool"
command -v curl >/dev/null 2>&1 || command -v wget >/dev/null 2>&1 || die "curl or wget is required to download appimagetool"

PYVER="$("$PYTHON_BIN" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
SITE="$APPDIR/usr/lib/python${PYVER}/site-packages"
LIBDIR="$APPDIR/usr/lib"
TYPELIBDIR="$LIBDIR/girepository-1.0"

HOST_TYPELIB_DIR=""
for d in /usr/lib64/girepository-1.0 /usr/lib/girepository-1.0 /usr/lib/x86_64-linux-gnu/girepository-1.0 /usr/local/lib/girepository-1.0; do
    if [[ -f "$d/Gtk-4.0.typelib" && -f "$d/Adw-1.typelib" ]]; then
        HOST_TYPELIB_DIR="$d"
        break
    fi
done
[[ -n "$HOST_TYPELIB_DIR" ]] || die "GTK4 and Adw typelibs not found on host (checked /usr/lib64 and /usr/lib girepository-1.0)"

HOST_LIB_DIR=""
for d in /usr/lib64 /usr/lib/x86_64-linux-gnu /usr/lib; do
    if [[ -f "$d/libgtk-4.so.1" && -f "$d/libadwaita-1.so.0" ]]; then
        HOST_LIB_DIR="$d"
        break
    fi
done
[[ -n "$HOST_LIB_DIR" ]] || die "libgtk-4.so.1 and libadwaita-1.so.0 not found on host"

info "Preparing $APPDIR (idempotent rebuild)"
rm -rf "$APPDIR"
mkdir -p "$SITE" "$LIBDIR" "$TYPELIBDIR" \
    "$APPDIR/usr/bin" \
    "$APPDIR/usr/share/applications" \
    "$APPDIR/usr/share/metainfo" \
    "$APPDIR/usr/share/icons/hicolor/scalable/apps" \
    "$DIST"

# 1) Project Python package and runtime dependency psutil (gi/PyGObject comes from host).
info "Bundling guardia_energia and psutil for Python $PYVER"
cp -a "$ROOT/src/guardia_energia" "$SITE/guardia_energia"
find "$SITE/guardia_energia" -type d -name __pycache__ -prune -exec rm -rf {} +

PSUTIL_SRC="$("$PYTHON_BIN" -c 'import os, psutil; print(os.path.dirname(psutil.__file__))' 2>/dev/null || true)"
if [[ -z "$PSUTIL_SRC" || ! -d "$PSUTIL_SRC" ]]; then
    die "psutil is not available to $PYTHON_BIN (install python3-psutil or pip install psutil)"
fi
cp -a "$PSUTIL_SRC" "$SITE/psutil"
find "$SITE/psutil" -type d -name __pycache__ -prune -exec rm -rf {} +
if [[ ! -f "$SITE/psutil/_psutil_linux.abi3.so" ]]; then
    die "Bundled psutil must use the CPython stable ABI to run across host Python versions"
fi

# 2) GI typelibs (small; bundling all host typelibs avoids missing transitive ones).
info "Bundling GI typelibs from $HOST_TYPELIB_DIR"
cp -a "$HOST_TYPELIB_DIR"/*.typelib "$TYPELIBDIR/"

# 3) Bundle GTK4/libadwaita and transitive shared libraries via ldd.
# Skip glibc/ld-linux and GPU/driver libraries so host graphics drivers are used.
should_skip() {
    local name="$1"
    case "$name" in
        linux-vdso.so*|ld-linux*|libc.so.6|libm.so.6|libpthread.so.0|libdl.so.2|\
        librt.so.1|libresolv.so.2|libnss_*|libnsl.so.*|libcrypt.so.*|libutil.so.*|\
        libgcc_s.so.*|libstdc++.so.*|libGL.so.*|libGLX*|libEGL.so.*|libgbm.so.*|\
        libdrm.so.*|libvulkan.so.*|libLLVM*|libva*|libglapi.so.*|libOSMesa*|libffi.so.*)
            return 0 ;;
    esac
    return 1
}

declare -A bundled=()
queue=("$HOST_LIB_DIR/libgtk-4.so.1" "$HOST_LIB_DIR/libadwaita-1.so.0")
info "Bundling GTK4/libadwaita shared libraries from $HOST_LIB_DIR"
while ((${#queue[@]} > 0)); do
    lib="${queue[0]}"
    queue=("${queue[@]:1}")
    name="$(basename "$lib")"
    should_skip "$name" && continue
    [[ -n "${bundled[$name]:-}" ]] && continue
    [[ -f "$lib" ]] || { echo "Warning: skipping missing library $lib" >&2; continue; }
    bundled["$name"]=1
    cp -L "$lib" "$LIBDIR/$name"

    while IFS= read -r line; do
        dep=""
        if [[ "$line" == *"=>"* ]]; then
            dep="${line#*=> }"
            dep="${dep%% *}"
        elif [[ "$line" == /* ]]; then
            dep="${line%% *}"
        fi
        [[ "$dep" == /* && -f "$dep" ]] || continue
        dep_name="$(basename "$dep")"
        should_skip "$dep_name" && continue
        if [[ -z "${bundled[$dep_name]:-}" ]]; then
            queue+=("$dep")
        fi
    done < <(ldd "$lib" 2>/dev/null || true)
done
info "Bundled ${#bundled[@]} shared libraries"

# 4) Desktop, metainfo and icon files (both AppDir root and usr/share).
cp "$ROOT/data/$APP_ID.desktop" "$APPDIR/usr/share/applications/$APP_ID.desktop"
cp "$ROOT/data/$APP_ID.metainfo.xml" "$APPDIR/usr/share/metainfo/$APP_ID.metainfo.xml"
ICON="$ROOT/data/icons/hicolor/scalable/apps/$APP_ID.svg"
[[ -f "$ICON" ]] || die "Application icon missing: $ICON"
cp "$ICON" "$APPDIR/usr/share/icons/hicolor/scalable/apps/$APP_ID.svg"
cp "$ICON" "$APPDIR/$APP_ID.svg"
# appimagetool requires a PNG .DirIcon for file managers / thumbnailers.
PNG_ICON="$APPDIR/$APP_ID.png"
if command -v magick >/dev/null 2>&1; then
    magick "$ICON" -background none -resize 256x256 "$PNG_ICON"
elif command -v convert >/dev/null 2>&1; then
    convert -background none -resize 256x256 "$ICON" "$PNG_ICON"
else
    echo "Warning: ImageMagick not found; .DirIcon will stay SVG" >&2
    ln -sf "$APP_ID.svg" "$APPDIR/.DirIcon"
fi
if [[ -f "$PNG_ICON" ]]; then
    ln -sf "$APP_ID.png" "$APPDIR/.DirIcon"
fi
# AppStream also checks the legacy .appdata.xml filename in AppImages.
ln -sf "$APP_ID.metainfo.xml" "$APPDIR/usr/share/metainfo/$APP_ID.appdata.xml"
# AppRoot desktop entry must invoke AppRun (AppImage specification).
sed 's|^Exec=.*|Exec=AppRun|' "$APPDIR/usr/share/applications/$APP_ID.desktop" > "$APPDIR/$APP_ID.desktop"

# 5) Launchers.
cp "$ROOT/packaging/AppRun" "$APPDIR/AppRun"
chmod 0755 "$APPDIR/AppRun"
ln -sf ../../AppRun "$APPDIR/usr/bin/guardia-energia"

# 6) Fetch appimagetool if needed.
mkdir -p "$TOOL_DIR"
if [[ ! -x "$TOOL" ]]; then
    info "Downloading appimagetool to $TOOL"
    if command -v curl >/dev/null 2>&1; then
        curl -fL --retry 3 -o "$TOOL" "$TOOL_URL"
    else
        wget -O "$TOOL" "$TOOL_URL"
    fi
    chmod +x "$TOOL"
fi

TOOL_FLAGS=()
if ! "$TOOL" --appimage-version >/dev/null 2>&1; then
    if ! "$TOOL" --appimage-extract-and-run --appimage-version >/dev/null 2>&1; then
        die "appimagetool cannot start (missing FUSE or corrupt download at $TOOL)"
    fi
    TOOL_FLAGS=(--appimage-extract-and-run)
    info "FUSE unavailable: using --appimage-extract-and-run"
fi

info "Creating $OUTPUT"
rm -f "$OUTPUT"
ARCH=x86_64 "$TOOL" "${TOOL_FLAGS[@]}" --no-appstream "$APPDIR" "$OUTPUT"
[[ -f "$OUTPUT" ]] || die "appimagetool did not produce $OUTPUT"
chmod +x "$OUTPUT"
info "Done: $OUTPUT"

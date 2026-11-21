#!/usr/bin/env bash
set -euo pipefail

if (( $# != 3 )); then
  echo "Usage: $0 PYTHON_STANDALONE_DIR APPIMAGETOOL OUTPUT.AppImage" >&2
  exit 2
fi
src=$(cd "$(dirname "$0")" && pwd)
python_root=$(realpath "$1")
tool=$(realpath "$2")
out=$(realpath -m "$3")
tmp=$(mktemp -d "${TMPDIR:-/tmp}/marvo-appimage.XXXXXXXX")
trap 'rm -r -- "$tmp"' EXIT
app="$tmp/Marvo.AppDir"
share="$app/usr/share/marvo-kg986w"
mkdir -p "$share"
cp -a "$python_root/." "$app/usr/"
find "$app/usr" -type d -name __pycache__ -prune -exec rm -r -- {} +
install -m755 "$src/AppRun" "$app/AppRun"
install -m644 "$src/marvo-kg986w.desktop" "$src/marvo-kg986w.svg" "$app/"
cp "$src/"{main.py,model.py,music.py,protocol.py,rgb_saver.py,usb_setup.py,70-marvo-kg986w.rules,marvo-kg986w.svg,README.md} "$share/"
cp -a "$src/assets" "$share/"
ln -sfn ../../AppRun "$app/usr/bin/marvo-kg986w"
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$tool" --no-appstream "$app" "$tmp/Marvo-Titan-98-x86_64.AppImage"
install -m755 "$tmp/Marvo-Titan-98-x86_64.AppImage" "$out"

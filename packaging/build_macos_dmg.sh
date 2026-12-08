#!/usr/bin/env bash
set -euo pipefail

ARCH="${1:-$(uname -m)}"
VERSION="${KETE_VERSION:-1.0.0}"

echo "==> Generating Kete.icns..."
python3 packaging/make_icon.py packaging/icon.png
ICONSET="packaging/Kete.iconset"
rm -rf "$ICONSET"
mkdir -p "$ICONSET"
for sz in 16 32 64 128 256 512; do
  sips -z "$sz" "$sz" packaging/icon.png --out "$ICONSET/icon_${sz}x${sz}.png" >/dev/null
  sz2=$((sz * 2))
  sips -z "$sz2" "$sz2" packaging/icon.png --out "$ICONSET/icon_${sz}x${sz}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o packaging/Kete.icns
rm -rf "$ICONSET"

echo "==> Building Kete.app with PyInstaller..."
rm -rf build dist
pyinstaller --clean --noconfirm packaging/kete.spec

echo "==> Copying intact tableauhyperapi/bin into Kete.app..."
HYPER_SRC="$(python3 -c 'import pathlib, tableauhyperapi; print(pathlib.Path(tableauhyperapi.__file__).parent / "bin")')"
HYPER_DST="dist/Kete.app/Contents/Frameworks/tableauhyperapi/bin"
rm -rf "$HYPER_DST"
mkdir -p "$(dirname "$HYPER_DST")"
cp -Rp "$HYPER_SRC" "$HYPER_DST"
chmod +x "$HYPER_DST/hyper/hyperd"

echo "==> Smoke-testing bundled hyperd inside Kete.app..."
"$HYPER_DST/hyper/hyperd" --version
python3 -c '
import tempfile
from pathlib import Path
from tableauhyperapi import HyperProcess, Telemetry

hyper_dir = Path("dist/Kete.app/Contents/Frameworks/tableauhyperapi/bin/hyper").resolve()
with tempfile.TemporaryDirectory() as tmp:
    with HyperProcess(
        telemetry=Telemetry.DO_NOT_SEND_USAGE_DATA_TO_TABLEAU,
        hyper_path=str(hyper_dir),
        parameters={"log_dir": tmp},
    ) as hyper:
        print("HyperProcess smoke test OK:", hyper.endpoint)
'

echo "==> Packaging Kete-${VERSION}-macOS-${ARCH}.dmg..."
STAGE="dist/dmg-stage"
rm -rf "$STAGE"
mkdir -p "$STAGE"
cp -R dist/Kete.app "$STAGE/Kete.app"
ln -s /Applications "$STAGE/Applications"

DMG_OUT="dist/Kete-${VERSION}-macOS-${ARCH}.dmg"
rm -f "$DMG_OUT"
hdiutil create \
  -volname "Kete" \
  -srcfolder "$STAGE" \
  -ov \
  -format UDZO \
  "$DMG_OUT"

echo "==> Done: $DMG_OUT"
ls -lh "$DMG_OUT"

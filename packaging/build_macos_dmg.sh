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

echo "==> Ad-hoc signing and verifying Kete.app bundle..."
codesign --force --deep --sign - dist/Kete.app
codesign --verify --deep --strict --verbose=2 dist/Kete.app

echo "==> Running full end-to-end self-test inside signed Kete.app..."
TEST_DATA="$(mktemp -d)"
KETE_DATA_DIR="$TEST_DATA" DATABASE_URL="sqlite:///$TEST_DATA/kete.db" \
  dist/Kete.app/Contents/MacOS/Kete --self-test
rm -rf "$TEST_DATA"

echo "==> Packaging Kete-${VERSION}-macOS-${ARCH}.dmg..."
STAGE="dist/dmg-stage"
rm -rf "$STAGE"
mkdir -p "$STAGE"
ditto dist/Kete.app "$STAGE/Kete.app"
codesign --verify --deep --strict "$STAGE/Kete.app"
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

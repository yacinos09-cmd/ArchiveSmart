#!/bin/bash
# Construit dist/ArchiVision.app puis l'image disque dist/ArchiVision-<version>-macOS-<arch>.dmg
# Prérequis : scripts/setup_dev.sh (environnement, FFmpeg, modèles visages).
set -euo pipefail
cd "$(dirname "$0")/.."
source .venv/bin/activate 2>/dev/null || true
VERSION="$(sed -nE 's/^version = "(.+)"/\1/p' pyproject.toml)"
ARCH="$(uname -m)"; [ "$ARCH" = "arm64" ] && LABEL="AppleSilicon" || LABEL="Intel"

pyinstaller packaging/archivision.spec --noconfirm --clean
APP="dist/ArchiVision.app"

# Autotest de l'application construite (sans interface)
"$APP/Contents/MacOS/ArchiVision" --selftest
rm -f "$APP/Contents/MacOS/selftest.log"

# Signature ad hoc de tout le paquet (indispensable sur Apple Silicon), puis vérification
codesign --force --deep --sign - "$APP"
codesign --verify --deep --strict "$APP"

# Image disque avec raccourci vers Applications (glisser-déposer)
STAGE="$(mktemp -d)"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
DMG="dist/ArchiVision-$VERSION-macOS-$LABEL.dmg"
rm -f "$DMG"
hdiutil create -volname "ArchiVision $VERSION" -srcfolder "$STAGE" -ov -format UDZO "$DMG"
rm -rf "$STAGE"
echo "Image disque : $DMG"

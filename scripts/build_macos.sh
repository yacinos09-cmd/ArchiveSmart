#!/bin/bash
# Construit dist/ArchiVision.app puis l'image disque dist/ArchiVision-<version>-macOS-AppleSilicon.dmg
# Prérequis : scripts/setup_dev.sh (environnement, FFmpeg, modèles visages).
set -uo pipefail
cd "$(dirname "$0")/.."
source .venv/bin/activate 2>/dev/null || true
VERSION="$(sed -nE 's/^version = "(.+)"/\1/p' pyproject.toml)"
ARCH="$(uname -m)"; [ "$ARCH" = "arm64" ] && LABEL="AppleSilicon" || LABEL="Intel"
APP="dist/ArchiVision.app"
mkdir -p dist logs-macos

# Échec d'une étape : message clair (et annotations visibles sur la page du run GitHub), puis arrêt
fail() {
  local stage="$1" log="$2"
  echo "ÉCHEC : $stage" >&2
  tail -60 "$log" >&2
  if [ -n "${GITHUB_ACTIONS:-}" ]; then
    echo "::error title=macOS - $stage::voir les lignes suivantes"
    { grep -E "Error|error|Traceback|Exception|failed|FAILED|No such file|not found|invalid" "$log" || tail -15 "$log"; } \
      | tail -9 | while IFS= read -r line; do echo "::error title=macOS - $stage::${line:0:300}"; done
  fi
  exit 1
}

echo "== 1/4 PyInstaller"
pyinstaller packaging/archivision.spec --noconfirm --clean > logs-macos/pyinstaller.log 2>&1 || fail "PyInstaller" logs-macos/pyinstaller.log
tail -3 logs-macos/pyinstaller.log
[ -x "$APP/Contents/MacOS/ArchiVision" ] || fail "PyInstaller (ArchiVision.app absent)" logs-macos/pyinstaller.log

echo "== 2/4 Autotest de l'application"
"$APP/Contents/MacOS/ArchiVision" --selftest > logs-macos/selftest.log 2>&1
code=$?
[ -f "$APP/Contents/MacOS/selftest.log" ] && cat "$APP/Contents/MacOS/selftest.log" >> logs-macos/selftest.log
rm -f "$APP/Contents/MacOS/selftest.log"
cat logs-macos/selftest.log
[ $code -eq 0 ] || fail "Autotest de l'application" logs-macos/selftest.log

echo "== 3/4 Signature"
# PyInstaller signe chaque binaire (signature ad hoc, indispensable sur Apple Silicon) ; on vérifie l'ensemble.
if ! codesign --verify --deep --strict "$APP" > logs-macos/codesign.log 2>&1; then
  cat logs-macos/codesign.log
  codesign --force --deep --sign - "$APP" >> logs-macos/codesign.log 2>&1 || fail "Signature ad hoc" logs-macos/codesign.log
  codesign --verify --deep --strict "$APP" >> logs-macos/codesign.log 2>&1 \
    || { cat logs-macos/codesign.log; [ -n "${GITHUB_ACTIONS:-}" ] && echo "::warning title=Signature macOS::$(tail -1 logs-macos/codesign.log)"; }
fi
codesign -dv "$APP" 2>&1 | grep -E "Signature|Identifier|Format" || true

echo "== 4/4 Image disque"
STAGE="$(mktemp -d)"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
DMG="dist/ArchiVision-$VERSION-macOS-$LABEL.dmg"
rm -f "$DMG"
hdiutil create -volname "ArchiVision $VERSION" -srcfolder "$STAGE" -ov -format UDZO "$DMG" > logs-macos/hdiutil.log 2>&1 \
  || fail "Image disque (hdiutil)" logs-macos/hdiutil.log
rm -rf "$STAGE"
echo "Image disque : $DMG"

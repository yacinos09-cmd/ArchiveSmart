#!/bin/bash
# Compile ffmpeg + ffprobe pour macOS (licence LGPL, aucun composant GPL), autonomes : ils ne dépendent que
# des bibliothèques système d'Apple. Accélération matérielle VideoToolbox (décodage, export H.264).
# Utilisation : scripts/build_ffmpeg_macos.sh [dossier_de_sortie]   (défaut : vendor/ffmpeg)
set -euo pipefail

VERSION="${FFMPEG_VERSION:-8.0.1}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${1:-$ROOT/vendor/ffmpeg}"
mkdir -p "$OUT" && OUT="$(cd "$OUT" && pwd)"      # chemin absolu : le script change ensuite de dossier
WORK="$(mktemp -d)"
export MACOSX_DEPLOYMENT_TARGET="${MACOSX_DEPLOYMENT_TARGET:-13.0}"
if [ -n "${GITHUB_ACTIONS:-}" ]; then          # échec visible sur la page publique du run
  trap 'echo "::error title=Compilation FFmpeg macOS::échec ligne $LINENO : $BASH_COMMAND"' ERR
fi

cd "$WORK"
echo "FFmpeg $VERSION ($(uname -m)), macOS minimum $MACOSX_DEPLOYMENT_TARGET"
if ! curl -fsSL "https://ffmpeg.org/releases/ffmpeg-$VERSION.tar.xz" -o ffmpeg.tar.xz; then
  echo "ffmpeg-$VERSION introuvable, repli sur 8.0"; VERSION=8.0
  curl -fsSL "https://ffmpeg.org/releases/ffmpeg-$VERSION.tar.xz" -o ffmpeg.tar.xz
fi
tar xf ffmpeg.tar.xz
cd "ffmpeg-$VERSION"

EXTRA=()
if [ "$(uname -m)" = "x86_64" ] && ! command -v nasm >/dev/null; then
  EXTRA+=(--disable-x86asm)        # sans nasm : fonctionne, un peu plus lent
fi

# --disable-autodetect : aucune bibliothèque Homebrew n'est liée par accident ; on n'active que des
# composants fournis par macOS. Les décodeurs natifs de FFmpeg couvrent H.264, HEVC, ProRes, DNxHD,
# MPEG-2, DV, AAC, PCM… ; VideoToolbox accélère H.264/HEVC/ProRes.
if ! ./configure \
  --prefix="$WORK/install" \
  --disable-gpl --disable-nonfree \
  --disable-autodetect \
  --enable-videotoolbox --enable-audiotoolbox \
  --enable-zlib --enable-bzlib --enable-iconv \
  --enable-static --disable-shared \
  --disable-doc --disable-ffplay --disable-debug --disable-network \
  --extra-cflags="-mmacosx-version-min=$MACOSX_DEPLOYMENT_TARGET" \
  --extra-ldflags="-mmacosx-version-min=$MACOSX_DEPLOYMENT_TARGET" \
  --extra-libs="-liconv -lz -lbz2 -framework CoreFoundation -framework CoreMedia -framework CoreVideo \
-framework CoreServices -framework VideoToolbox -framework AudioToolbox -framework Security" \
  ${EXTRA[@]+"${EXTRA[@]}"}; then           # (syntaxe compatible avec le bash 3.2 de macOS)
  echo "Échec de ./configure :" >&2
  tail -40 ffbuild/config.log >&2 || true
  if [ -n "${GITHUB_ACTIONS:-}" ]; then
    echo "::error title=FFmpeg configure en échec::$(tail -25 ffbuild/config.log | awk '{printf "%s%%0A", $0}')"
  fi
  exit 1
fi
trap - ERR
if ! make -j"$(sysctl -n hw.ncpu)" > make.log 2>&1; then
  grep -E "error:|Error [0-9]|Undefined symbols|referenced from|ld: " make.log | head -30 >&2 || tail -40 make.log >&2
  if [ -n "${GITHUB_ACTIONS:-}" ]; then
    echo "::error title=Compilation FFmpeg $VERSION en échec::$( (grep -E 'Undefined symbols|  \"_|ld: |error:' make.log || tail -25 make.log) | head -25 | awk '{printf "%s%%0A", $0}')"
  fi
  exit 1
fi
tail -3 make.log

mkdir -p "$OUT"
cp ffmpeg ffprobe "$OUT/"
cp COPYING.LGPLv2.1 "$OUT/LICENSE-FFmpeg.txt"
echo "FFmpeg $VERSION — LGPL 2.1 — source : https://ffmpeg.org/releases/ffmpeg-$VERSION.tar.xz" \
  > "$OUT/SOURCE-FFmpeg.txt"

# Vérifications : licence et absence de dépendance hors système
"$OUT/ffmpeg" -hide_banner -version | head -3 || true
if "$OUT/ffmpeg" -hide_banner -version | grep -q -- "--enable-gpl"; then
  echo "ERREUR : build GPL" >&2; exit 1
fi
if otool -L "$OUT/ffmpeg" "$OUT/ffprobe" | tail -n +2 | grep -v ":$" | grep -vE "^\s+(/usr/lib/|/System/)"; then
  echo "ERREUR : dépendance hors système" >&2; exit 1
fi
"$OUT/ffmpeg" -hide_banner -encoders 2>/dev/null | grep -E "videotoolbox|aac |mpeg4" || true
rm -rf "$WORK"

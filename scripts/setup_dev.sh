#!/bin/bash
# Prépare l'environnement de développement macOS (Python 3.12 requis : python.org ou « brew install python@3.12 »)
set -euo pipefail
cd "$(dirname "$0")/.."
PY="$(command -v python3.12 || command -v python3)"
"$PY" -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e ".[dev]"
if [ ! -x vendor/ffmpeg/ffmpeg ]; then
  echo
  echo "FFmpeg absent de vendor/ffmpeg : compilation (une dizaine de minutes, outils Xcode requis :"
  echo "xcode-select --install)…"
  scripts/build_ffmpeg_macos.sh
fi
mkdir -p vendor/models
base="https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models"
[ -f vendor/models/face_detection_yunet_2023mar.onnx ] || \
  curl -fsSL "$base/face_detection_yunet/face_detection_yunet_2023mar.onnx" -o vendor/models/face_detection_yunet_2023mar.onnx
[ -f vendor/models/face_recognition_sface_2021dec.onnx ] || \
  curl -fsSL "$base/face_recognition_sface/face_recognition_sface_2021dec.onnx" -o vendor/models/face_recognition_sface_2021dec.onnx
echo
echo "Environnement prêt. Lancer : scripts/run.sh"

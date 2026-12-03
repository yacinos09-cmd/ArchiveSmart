#!/bin/bash
# Lance ArchiVision depuis les sources (macOS / Linux)
cd "$(dirname "$0")/.."
source .venv/bin/activate
# Décommentez pour tester l'interface sans télécharger de modèle Whisper :
# export ARCHIVISION_FAKE_ASR=1
python -m archivision

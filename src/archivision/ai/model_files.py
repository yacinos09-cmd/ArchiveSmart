"""Emplacement et téléchargement des modèles de vision (phase 2)."""
from __future__ import annotations

import sys
import urllib.request
from pathlib import Path

from ..config import app_dir, data_root

# Détection de visages YuNet (MIT) et reconnaissance SFace (Apache-2.0), modèles officiels OpenCV Zoo.
FACE_MODELS = {
    "face_detection_yunet_2023mar.onnx":
        "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/"
        "face_detection_yunet_2023mar.onnx",
    "face_recognition_sface_2021dec.onnx":
        "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_recognition_sface/"
        "face_recognition_sface_2021dec.onnx",
}

# SigLIP 2 (Apache-2.0), export ONNX quantifié : recherche d'images par description, multilingue.
SIGLIP_REPO = "onnx-community/siglip2-base-patch16-256-ONNX"
SIGLIP_DIR = "siglip2-base-patch16-256"
SIGLIP_FILES = ("onnx/vision_model_quantized.onnx", "onnx/text_model_quantized.onnx", "tokenizer.json")
SIGLIP_SIZE = 256


def _bundled_roots() -> list[Path]:
    roots = []
    if hasattr(sys, "_MEIPASS"):
        roots.append(Path(sys._MEIPASS) / "vendor" / "models")
    roots.append(app_dir() / "vendor" / "models")
    roots.append(data_root() / "models" / "faces")
    return roots


def face_model(name: str) -> Path:
    """Chemin du modèle visage : livré avec l'application, sinon téléchargé une fois."""
    for root in _bundled_roots():
        if (root / name).is_file():
            return root / name
    dst = data_root() / "models" / "faces" / name
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".part")
    with urllib.request.urlopen(FACE_MODELS[name], timeout=120) as r, open(tmp, "wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
    tmp.replace(dst)
    return dst


def siglip_dir() -> Path:
    """Dossier du modèle SigLIP 2 : copie locale (hors ligne) ou téléchargement unique depuis Hugging Face."""
    d = data_root() / "models" / SIGLIP_DIR
    for cand in [r / SIGLIP_DIR for r in _bundled_roots()[:2]] + [d]:
        if all((cand / f).is_file() for f in SIGLIP_FILES):
            return cand
    from huggingface_hub import hf_hub_download

    for f in SIGLIP_FILES:
        hf_hub_download(SIGLIP_REPO, f, local_dir=str(d))
    return d

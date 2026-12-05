"""Emplacement et téléchargement des modèles d'analyse (vision, texte à l'écran, voix)."""
from __future__ import annotations

import io
import json
import sys
import urllib.request
import zipfile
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


# Texte à l'écran : modèles PP-OCRv3 (PaddleOCR, Apache-2.0) tels que distribués dans le paquet PyPI
# rapidocr-onnxruntime 1.2.3 (Apache-2.0). Seuls les deux fichiers ONNX sont utilisés.
OCR_DIR = "ppocr-v3"
OCR_FILES = {"det.onnx": "rapidocr_onnxruntime/models/ch_PP-OCRv3_det_infer.onnx",
             "rec.onnx": "rapidocr_onnxruntime/models/ch_PP-OCRv3_rec_infer.onnx"}
OCR_WHEEL = ("https://pypi.org/pypi/rapidocr-onnxruntime/1.2.3/json", "rapidocr_onnxruntime-1.2.3-py3-none-any.whl")

# Voix : CAM++ (3D-Speaker, Apache-2.0) entraîné sur VoxCeleb, export ONNX de sherpa-onnx
VOICE_MODEL = "3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx"
VOICE_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/"
             + VOICE_MODEL)


def _download(url: str, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(dst.suffix + ".part")
    with urllib.request.urlopen(url, timeout=300) as r, open(tmp, "wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
    tmp.replace(dst)


def ocr_dir() -> Path:
    """Modèles OCR : livrés avec l'application (vendor/models/ppocr-v3), sinon extraits une fois du paquet PyPI."""
    for root in _bundled_roots()[:2] + [data_root() / "models"]:
        cand = root / OCR_DIR
        if all((cand / f).is_file() for f in OCR_FILES):
            return cand
    d = data_root() / "models" / OCR_DIR
    d.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(OCR_WHEEL[0], timeout=60) as r:
        info = json.load(r)
    url = next(u["url"] for u in info["urls"] if u["filename"] == OCR_WHEEL[1])
    with urllib.request.urlopen(url, timeout=300) as r:
        wheel = zipfile.ZipFile(io.BytesIO(r.read()))
    for name, member in OCR_FILES.items():
        (d / name).write_bytes(wheel.read(member))
    return d


def voice_model() -> Path:
    """Modèle de signature vocale : livré avec l'application, sinon téléchargé une fois (~30 Mo)."""
    for root in _bundled_roots()[:2] + [data_root() / "models"]:
        if (root / VOICE_MODEL).is_file():
            return root / VOICE_MODEL
    dst = data_root() / "models" / VOICE_MODEL
    _download(VOICE_URL, dst)
    return dst

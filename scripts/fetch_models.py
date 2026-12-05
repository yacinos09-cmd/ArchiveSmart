"""Télécharge dans vendor/models les modèles livrés avec ArchiVision (utilisé par la compilation GitHub et
l'installation de développement). Ne dépend que de la bibliothèque standard.

  visages : YuNet (MIT) + SFace (Apache 2.0), OpenCV Zoo
  texte à l'écran : PP-OCRv3 détection + reconnaissance (Apache 2.0), extraits du paquet PyPI rapidocr-onnxruntime
  voix : CAM++ VoxCeleb (Apache 2.0), export ONNX de sherpa-onnx
Le modèle SigLIP 2 (~400 Mo) n'est pas livré : il est téléchargé au premier usage de l'analyse visuelle.
"""
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from archivision.ai import model_files as mf  # noqa: E402

MIN_SIZES = {  # contrôle d'intégrité grossier (octets)
    "face_detection_yunet_2023mar.onnx": 200_000,
    "face_recognition_sface_2021dec.onnx": 30_000_000,
    mf.VOICE_MODEL: 25_000_000,
    f"{mf.OCR_DIR}/det.onnx": 2_000_000,
    f"{mf.OCR_DIR}/rec.onnx": 10_000_000,
}


def main() -> int:
    out = ROOT / "vendor" / "models"
    out.mkdir(parents=True, exist_ok=True)
    for name, url in {**mf.FACE_MODELS, mf.VOICE_MODEL: mf.VOICE_URL}.items():
        if not (out / name).is_file():
            print(f"téléchargement de {name}…", flush=True)
            mf._download(url, out / name)
    ocr = out / mf.OCR_DIR
    if not all((ocr / f).is_file() for f in mf.OCR_FILES):
        import io
        import json
        import zipfile

        print("téléchargement des modèles de texte à l'écran (PP-OCRv3)…", flush=True)
        with urllib.request.urlopen(mf.OCR_WHEEL[0], timeout=60) as r:
            url = next(u["url"] for u in json.load(r)["urls"] if u["filename"] == mf.OCR_WHEEL[1])
        with urllib.request.urlopen(url, timeout=300) as r:
            wheel = zipfile.ZipFile(io.BytesIO(r.read()))
        ocr.mkdir(exist_ok=True)
        for name, member in mf.OCR_FILES.items():
            (ocr / name).write_bytes(wheel.read(member))
    ok = True
    for rel, minimum in MIN_SIZES.items():
        size = (out / rel).stat().st_size if (out / rel).is_file() else 0
        print(f"{rel:45s} {size / 1e6:8.1f} Mo")
        ok &= size >= minimum
    if not ok:
        print("ERREUR : modèle absent ou incomplet", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

"""Vision locale : vecteurs SigLIP 2 (recherche d'images par description) et visages (YuNet + SFace)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np


def l2norm(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=np.float32)
    n = np.linalg.norm(x, axis=-1, keepdims=True)
    return x / np.maximum(n, 1e-9)


def read_image(path: str | Path) -> np.ndarray:
    """Image RGB uint8 ; accepte les chemins Windows avec accents (cv2.imread ne le fait pas)."""
    import cv2

    data = np.fromfile(str(path), dtype=np.uint8)
    bgr = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if bgr is None:
        raise ValueError(f"Image illisible : {Path(path).name}")
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


# ---------------------------------------------------------------- SigLIP 2 (images <-> texte)
class SiglipEmbedder:
    """Encodeurs image et texte SigLIP 2 en ONNX (CPU). Les vecteurs sont normalisés : produit scalaire = cosinus."""

    def __init__(self, threads: int = 4, model_dir: Path | None = None):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        from .model_files import SIGLIP_DIR, SIGLIP_SIZE, siglip_dir

        d = model_dir or siglip_dir()
        so = ort.SessionOptions()
        so.intra_op_num_threads = max(1, threads)
        prov = ["CPUExecutionProvider"]
        self.vision = ort.InferenceSession(str(d / "onnx" / "vision_model_quantized.onnx"), so, providers=prov)
        self.text_sess = ort.InferenceSession(str(d / "onnx" / "text_model_quantized.onnx"), so, providers=prov)
        self.tok = Tokenizer.from_file(str(d / "tokenizer.json"))
        self.tok.no_padding()
        self.tok.no_truncation()
        self.eos = self.tok.token_to_id("<eos>")
        self.pad = self.tok.token_to_id("<pad>") or 0
        self.size = SIGLIP_SIZE
        self.name = f"{SIGLIP_DIR}-q8"
        self._vin = self.vision.get_inputs()[0].name
        self._tin = self.text_sess.get_inputs()[0].name
        self._vout = self._pooled(self.vision)
        self._tout = self._pooled(self.text_sess)

    @staticmethod
    def _pooled(sess) -> int:
        names = [o.name for o in sess.get_outputs()]
        for wanted in ("pooler_output", "image_embeds", "text_embeds"):
            if wanted in names:
                return names.index(wanted)
        return 1 if len(names) > 1 else 0

    def images(self, frames_rgb: list[np.ndarray], batch: int = 16) -> np.ndarray:
        import cv2

        out = []
        for i in range(0, len(frames_rgb), batch):
            chunk = [cv2.resize(f, (self.size, self.size), interpolation=cv2.INTER_AREA)
                     for f in frames_rgb[i:i + batch]]
            x = np.stack(chunk).astype(np.float32) / 255.0
            x = ((x - 0.5) / 0.5).transpose(0, 3, 1, 2)            # SigLIP : moyenne 0,5, écart-type 0,5, NCHW
            out.append(self.vision.run(None, {self._vin: x})[self._vout])
        return l2norm(np.concatenate(out)) if out else np.zeros((0, 768), np.float32)

    def text(self, query: str) -> np.ndarray:
        # SigLIP 2 : texte en minuscules, jeton <eos> final, complété à 64 jetons avec <pad>
        ids = self.tok.encode(query.lower().strip(), add_special_tokens=False).ids[:63]
        if self.eos is not None:
            ids.append(self.eos)
        ids += [self.pad] * (64 - len(ids))
        x = np.asarray([ids], dtype=np.int64)
        return l2norm(self.text_sess.run(None, {self._tin: x})[self._tout])[0]


class FakeEmbedder:
    """Moteur de démonstration (ARCHIVISION_FAKE_VISION=1) : couleur dominante, mots « rouge / vert / bleu »."""
    name = "fake-colors"
    WORDS = {"rouge": 0, "red": 0, "vert": 1, "green": 1, "bleu": 2, "blue": 2}

    def images(self, frames_rgb, batch=16):
        v = [np.concatenate([f.reshape(-1, 3).mean(0) / 255.0, [0.05] * 5]) for f in frames_rgb]
        return l2norm(np.array(v)) if v else np.zeros((0, 8), np.float32)

    def text(self, query):
        v = np.full(8, 0.01, np.float32)
        for w in query.lower().split():
            if w in self.WORDS:
                v[self.WORDS[w]] = 1.0
        return l2norm(v)


def make_embedder(threads: int = 4):
    if os.environ.get("ARCHIVISION_FAKE_VISION") == "1":
        return FakeEmbedder()
    return SiglipEmbedder(threads)


# ---------------------------------------------------------------- Visages
@dataclass
class Face:
    box: tuple[float, float, float, float]     # x, y, w, h normalisés (0..1)
    score: float
    vec: np.ndarray                             # signature SFace normalisée (128)

    @property
    def area(self) -> float:
        return self.box[2] * self.box[3]


class FaceAnalyzer:
    """Détection YuNet + signature SFace (OpenCV). Deux visages de la même personne : cosinus ≳ 0,36."""
    name = "yunet2023+sface2021"

    def __init__(self, min_score: float = 0.8):
        import cv2

        from .model_files import face_model

        self.cv2 = cv2
        self.det = cv2.FaceDetectorYN.create(str(face_model("face_detection_yunet_2023mar.onnx")), "",
                                             (320, 320), min_score, 0.3, 50)
        self.rec = cv2.FaceRecognizerSF.create(str(face_model("face_recognition_sface_2021dec.onnx")), "")

    def analyze(self, rgb: np.ndarray, min_size: int = 32) -> list[Face]:
        cv2 = self.cv2
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        h, w = bgr.shape[:2]
        self.det.setInputSize((w, h))
        _, found = self.det.detect(bgr)
        out: list[Face] = []
        if found is None:
            return out
        for f in found:
            x, y, fw, fh = (float(v) for v in f[:4])
            if min(fw, fh) < min_size:
                continue
            aligned = self.rec.alignCrop(bgr, f)
            vec = l2norm(self.rec.feature(aligned).flatten())
            box = (max(0.0, x / w), max(0.0, y / h), min(1.0, fw / w), min(1.0, fh / h))
            out.append(Face(box, float(f[14]), vec))
        return out

    def reference(self, path: str | Path) -> Face:
        """Visage principal d'une photo de référence (le plus grand)."""
        import cv2

        rgb = read_image(path)
        h, w = rgb.shape[:2]
        scale = min(1.0, 1280 / max(h, w))
        if scale < 1:
            rgb = cv2.resize(rgb, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
        faces = self.analyze(rgb, min_size=24)
        if not faces:
            raise ValueError(f"Aucun visage détecté dans « {Path(path).name} ». Choisissez une photo où le visage "
                             "est net, de face et assez grand.")
        return max(faces, key=lambda f: f.area)

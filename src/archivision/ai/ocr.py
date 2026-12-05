"""Texte à l'écran (OCR) : détection DB + reconnaissance CRNN/CTC des modèles PP-OCRv3, exécutés avec ONNX Runtime.

Implémentation autonome (OpenCV + NumPy) des pré- et post-traitements de PaddleOCR / RapidOCR, sans dépendance
supplémentaire. Le jeu de caractères est lu dans les métadonnées du modèle de reconnaissance : chiffres, lettres
latines (dont é, è, à, É), ponctuation et sinogrammes. La recherche ignorant les accents, un accent manqué
n'empêche pas de retrouver un bandeau.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

_MEAN = np.array([0.485, 0.456, 0.406], np.float32)
_STD = np.array([0.229, 0.224, 0.225], np.float32)


@dataclass
class TextLine:
    text: str
    score: float
    box: tuple[float, float, float, float]      # x, y, w, h normalisés (0..1)


class OcrEngine:
    name = "ppocr-v3"

    def __init__(self, threads: int = 4, model_dir: Path | None = None, min_side: int = 544, max_side: int = 1600):
        import onnxruntime as ort

        from .model_files import ocr_dir

        d = model_dir or ocr_dir()
        so = ort.SessionOptions()
        so.intra_op_num_threads = max(1, threads)
        prov = ["CPUExecutionProvider"]
        self.det = ort.InferenceSession(str(d / "det.onnx"), so, providers=prov)
        self.rec = ort.InferenceSession(str(d / "rec.onnx"), so, providers=prov)
        chars = self.rec.get_modelmeta().custom_metadata_map["character"].splitlines()
        self.vocab = ["", *chars, " "]                       # 0 = blanc CTC, espace en dernier
        self.min_side, self.max_side = min_side, max_side

    # ---------- Détection (DB) ----------
    def _det_input(self, bgr: np.ndarray) -> tuple[np.ndarray, float, float]:
        import cv2

        h, w = bgr.shape[:2]
        scale = max(1.0, self.min_side / min(h, w))
        scale = min(scale, self.max_side / max(h, w))
        rh = max(32, int(round(h * scale / 32)) * 32)
        rw = max(32, int(round(w * scale / 32)) * 32)
        img = cv2.resize(bgr, (rw, rh)).astype(np.float32) / 255.0
        img = ((img - _MEAN) / _STD).transpose(2, 0, 1)[None]
        return img, w / rw, h / rh

    def detect(self, bgr: np.ndarray, thresh: float = 0.3, box_thresh: float = 0.5,
               unclip: float = 1.6) -> list[np.ndarray]:
        import cv2

        x, sx, sy = self._det_input(bgr)
        pred = self.det.run(None, {self.det.get_inputs()[0].name: x})[0][0, 0]
        bitmap = cv2.dilate((pred > thresh).astype(np.uint8), np.ones((2, 2), np.uint8))
        contours, _ = cv2.findContours(bitmap, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        h, w = bgr.shape[:2]
        boxes = []
        for c in contours[:1000]:
            if len(c) < 4:
                continue
            (cx, cy), (bw, bh), ang = cv2.minAreaRect(c)
            if min(bw, bh) < 3:
                continue
            # score moyen de la zone : élimine les faux positifs
            x0, y0, cw, ch = cv2.boundingRect(c)
            mask = np.zeros((ch, cw), np.uint8)
            cv2.fillPoly(mask, [c.reshape(-1, 2) - [x0, y0]], 1)
            if mask.sum() == 0 or float(pred[y0:y0 + ch, x0:x0 + cw][mask > 0].mean()) < box_thresh:
                continue
            d = bw * bh * unclip / (2 * (bw + bh))            # agrandissement du noyau de texte détecté
            pts = cv2.boxPoints(((cx, cy), (bw + 2 * d, bh + 2 * d), ang))
            pts[:, 0] = np.clip(pts[:, 0] * sx, 0, w - 1)
            pts[:, 1] = np.clip(pts[:, 1] * sy, 0, h - 1)
            boxes.append(pts.astype(np.float32))
        return boxes

    @staticmethod
    def _crop(bgr: np.ndarray, pts: np.ndarray) -> np.ndarray | None:
        import cv2

        s = pts.sum(1)
        diff = np.diff(pts, axis=1).ravel()
        tl, br = pts[np.argmin(s)], pts[np.argmax(s)]
        tr, bl = pts[np.argmin(diff)], pts[np.argmax(diff)]
        quad = np.array([tl, tr, br, bl], np.float32)
        cw = int(max(np.linalg.norm(tl - tr), np.linalg.norm(bl - br)))
        ch = int(max(np.linalg.norm(tl - bl), np.linalg.norm(tr - br)))
        if cw < 4 or ch < 4:
            return None
        dst = np.array([[0, 0], [cw, 0], [cw, ch], [0, ch]], np.float32)
        crop = cv2.warpPerspective(bgr, cv2.getPerspectiveTransform(quad, dst), (cw, ch),
                                   borderMode=cv2.BORDER_REPLICATE, flags=cv2.INTER_CUBIC)
        if ch / cw >= 1.5:                                    # texte vertical
            crop = np.rot90(crop)
        return crop

    # ---------- Reconnaissance (CTC) ----------
    def recognize(self, crops: list[np.ndarray], batch: int = 8) -> list[tuple[str, float]]:
        import cv2

        out: list[tuple[str, float]] = [("", 0.0)] * len(crops)
        order = np.argsort([c.shape[1] / c.shape[0] for c in crops])
        name = self.rec.get_inputs()[0].name
        for i in range(0, len(order), batch):
            idx = order[i:i + batch]
            ratio = max(crops[j].shape[1] / crops[j].shape[0] for j in idx)
            width = max(32, int(48 * ratio))
            x = np.zeros((len(idx), 3, 48, width), np.float32)
            for k, j in enumerate(idx):
                c = crops[j]
                rw = min(width, int(math.ceil(48 * c.shape[1] / c.shape[0])))
                img = cv2.resize(c, (rw, 48)).astype(np.float32) / 255.0
                x[k, :, :, :rw] = ((img - 0.5) / 0.5).transpose(2, 0, 1)
            probs = self.rec.run(None, {name: x})[0]
            for k, j in enumerate(idx):
                out[j] = self._decode(probs[k])
        return out

    def _decode(self, p: np.ndarray) -> tuple[str, float]:
        ids, conf = p.argmax(1), p.max(1)
        chars, scores, prev = [], [], -1
        for t, i in enumerate(ids):
            if i != 0 and i != prev and i < len(self.vocab):
                chars.append(self.vocab[i])
                scores.append(float(conf[t]))
            prev = i
        return "".join(chars).strip(), (float(np.mean(scores)) if scores else 0.0)

    # ---------- Image complète ----------
    def read(self, rgb: np.ndarray, min_score: float = 0.6, min_height: float = 0.012) -> list[TextLine]:
        """Lignes de texte d'une image RGB, de haut en bas. Ignore les textes minuscules (< 1,2 % de la hauteur)."""
        import cv2

        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        h, w = bgr.shape[:2]
        boxes = self.detect(bgr)
        crops, keep = [], []
        for b in boxes:
            c = self._crop(bgr, b)
            if c is not None:
                crops.append(c)
                keep.append(b)
        if not crops:
            return []
        lines = []
        for b, (text, score) in zip(keep, self.recognize(crops)):
            x0, y0 = b.min(0)
            x1, y1 = b.max(0)
            if score < min_score or len(re.sub(r"\W", "", text)) < 2 or (y1 - y0) / h < min_height:
                continue
            lines.append(TextLine(text, score, (float(x0 / w), float(y0 / h), float((x1 - x0) / w),
                                                float((y1 - y0) / h))))
        return reading_order(lines)


def reading_order(lines: list[TextLine]) -> list[TextLine]:
    """Ordre de lecture : ligne par ligne de haut en bas (blocs dont les centres verticaux sont à moins d'une
    demi-hauteur), puis de gauche à droite dans chaque ligne."""
    rows: list[list[TextLine]] = []
    for ln in sorted(lines, key=lambda t: t.box[1] + t.box[3] / 2):
        yc = ln.box[1] + ln.box[3] / 2
        if rows:
            last = rows[-1][0]
            if abs(yc - (last.box[1] + last.box[3] / 2)) < max(ln.box[3], last.box[3]) / 2:
                rows[-1].append(ln)
                continue
        rows.append([ln])
    return [ln for row in rows for ln in sorted(row, key=lambda t: t.box[0])]


def normalize(text: str) -> str:
    """Forme indexée d'une ligne : minuscules sans accents ni ponctuation, confusions de lecture courantes
    corrigées (« DJIB0UTI » -> « djibouti »), chiffres séparés des lettres (« djibouti2016 » -> « djibouti 2016 »)."""
    import unicodedata

    t = unicodedata.normalize("NFKD", text.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"(?<=[a-z])0(?=[a-z])", "o", t)           # zéro lu au milieu d'un mot
    t = re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", t)
    return " ".join(re.findall(r"\w+", t))


class ScreenTextTracker:
    """Suit les lignes de texte d'image en image : un bandeau affiché 12 s devient une seule entrée [début, fin]
    malgré les petites variations de lecture d'une image à l'autre."""

    def __init__(self, every_ms: int, similarity: float = 0.75):
        self.every_ms = every_ms
        self.similarity = similarity
        self.open: list[dict] = []
        self.done: list[dict] = []

    def _match(self, line: TextLine, key: str) -> dict | None:
        from difflib import SequenceMatcher

        best, best_r = None, self.similarity
        for o in self.open:
            if abs(o["box"][1] - line.box[1]) > 0.06:
                continue
            r = SequenceMatcher(None, o["key"], key).ratio()
            if r >= best_r:
                best, best_r = o, r
        return best

    def add(self, ts: int, lines: list[TextLine]) -> None:
        seen = set()
        for line in lines:
            key = normalize(line.text)
            if not key:
                continue
            o = self._match(line, key)
            if o is None:
                o = {"start": ts, "last": ts, "text": line.text, "key": key, "score": line.score, "box": line.box}
                self.open.append(o)
            else:
                o["last"] = ts
                if line.score > o["score"]:                   # garde la meilleure lecture
                    o.update(text=line.text, key=key, score=line.score, box=line.box)
            seen.add(id(o))
        still = []
        for o in self.open:
            if id(o) in seen or ts - o["last"] <= self.every_ms:   # tolère une image manquée
                still.append(o)
            else:
                self.done.append(o)
        self.open = still

    def finish(self) -> list[dict]:
        self.done.extend(self.open)
        self.open = []
        for o in self.done:
            o["end"] = o["last"] + self.every_ms
        return sorted(self.done, key=lambda o: (o["start"], o["box"][1]))

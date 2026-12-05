"""Étapes du pipeline d'indexation. Chaque étape est idempotente : relancée, elle remplace ses résultats."""
from __future__ import annotations

import re
import shutil
import sqlite3
import time
from collections import Counter
from pathlib import Path
from typing import Callable

from ..config import Settings, data_root
from ..infra import ffmpeg
from ..infra.db import Tx
from ..services.library_service import resolve_media_path


class StepError(RuntimeError):
    pass


class Context:
    """Ressources partagées par les étapes dans le processus d'indexation (modèles chargés une fois)."""

    def __init__(self, settings: Settings, profile: str, con: sqlite3.Connection | None = None):
        self.settings = settings
        self.profile = profile
        self.con = con
        self._transcriber = None
        self._fallback_note = ""
        self._embedder = None
        self._faces = None
        self._ocr = None
        self._voice = None

    @property
    def ocr(self):
        """Lecture du texte à l'écran (PP-OCRv3), livrée avec l'application."""
        if self._ocr is None:
            from ..ai.ocr import OcrEngine

            self._status("Préparation de la lecture du texte à l'écran…")
            self._ocr = OcrEngine(self.settings.cpu_threads)
            self._status("Lecture du texte à l'écran prête")
        return self._ocr

    @property
    def voice(self):
        """Signature vocale (CAM++), livrée avec l'application."""
        if self._voice is None:
            from ..ai.voice import make_voice_embedder

            self._status("Préparation de la reconnaissance des voix…")
            self._voice = make_voice_embedder(self.settings.cpu_threads)
            self._status("Reconnaissance des voix prête")
        return self._voice

    @property
    def embedder(self):
        """Modèle SigLIP 2 (images <-> texte), chargé une fois ; téléchargé au premier usage (~400 Mo)."""
        if self._embedder is None:
            from ..ai.vision import make_embedder

            self._status("Préparation du modèle d'analyse des images (SigLIP 2) — au premier lancement il est "
                         "téléchargé (environ 400 Mo)…")
            try:
                self._embedder = make_embedder(self.settings.cpu_threads)
            except Exception as exc:
                self._status(f"Échec du chargement du modèle d'analyse des images : {exc}")
                raise RuntimeError(f"Modèle d'analyse des images indisponible ({exc}). Vérifiez la connexion "
                                   "Internet pour le premier téléchargement.") from exc
            self._status(f"Modèle d'analyse des images prêt : {self._embedder.name}")
        return self._embedder

    @property
    def faces(self):
        """Détection et reconnaissance de visages (YuNet + SFace, livrés avec l'application)."""
        if self._faces is None:
            from ..ai.vision import FaceAnalyzer

            self._faces = FaceAnalyzer()
        return self._faces

    def _status(self, text: str) -> None:
        if self.con is not None:
            from .jobs import set_status

            set_status(self.con, text)

    @property
    def transcriber(self):
        if self._transcriber is None:
            from ..ai.hardware import PROFILES
            from ..ai.transcriber import make_transcriber

            name = self.settings.whisper_model
            if name in ("", "auto"):
                name = PROFILES[self.profile][0]
            models = data_root() / "models"
            self._status(f"Préparation du modèle de transcription « {name} » — au premier lancement il est "
                         f"téléchargé (0,5 à 1,6 Go selon le modèle), cela peut prendre plusieurs minutes…")
            try:
                self._transcriber = make_transcriber(self.profile, models, self.settings.whisper_model,
                                                     self.settings.cpu_threads)
            except Exception as exc:
                self._status(f"Échec du chargement du modèle « {name} » : {exc}")
                raise RuntimeError(
                    f"Modèle de transcription « {name} » indisponible ({exc}). Vérifiez la connexion Internet "
                    f"pour le premier téléchargement, ou copiez le modèle dans {models / ('faster-whisper-' + name)}"
                ) from exc
            self._status(f"Modèle de transcription prêt : {self._transcriber.name}" + self._fallback_note)
        return self._transcriber

    def fall_back_to_cpu(self, reason: str) -> bool:
        """Erreur GPU pendant l'inférence (DLL CUDA manquante, mémoire vidéo saturée…) : on repasse sur le
        processeur pour toute la suite de la session. Renvoie False si l'on était déjà sur processeur."""
        if self.profile == "cpu":
            return False
        from ..ai.hardware import GPU_PACK_HINT

        self.profile = "cpu"
        self._transcriber = None
        self._fallback_note = (f" — GPU inutilisable ({reason[:160]}), transcription sur le processeur. "
                               f"{GPU_PACK_HINT}")
        self._status("Bascule sur le processeur" + self._fallback_note)
        return True


_GPU_ERROR = re.compile(r"cublas|cudnn|cuda|out of memory", re.IGNORECASE)


def _media(con: sqlite3.Connection, media_id: int) -> sqlite3.Row:
    row = con.execute("SELECT * FROM media WHERE id=?", (media_id,)).fetchone()
    if row is None:
        raise StepError("Vidéo retirée de la bibliothèque.")
    return row


def _path(con: sqlite3.Connection, media_id: int) -> Path:
    p = resolve_media_path(con, media_id)
    if p is None:
        with Tx(con):
            con.execute("UPDATE media SET status='missing' WHERE id=?", (media_id,))
        raise StepError("Fichier introuvable (disque débranché ou fichier déplacé).")
    return p


def step_probe(con, media_id, ctx, progress):
    info = ffmpeg.probe(_path(con, media_id))
    if not info["has_video"] and not info["audio_tracks"]:
        raise StepError("Aucun flux vidéo ni audio lisible.")
    m = _media(con, media_id)
    shot_date = m["shot_date"] or (info["creation_time"] or "")[:10] or None
    with Tx(con):
        con.execute(
            """UPDATE media SET duration_ms=?, width=?, height=?, fps=?, video_codec=?, audio_codec=?,
               audio_tracks=?, start_tc=?, shot_date=? WHERE id=?""",
            (info["duration_ms"], info["width"], info["height"], info["fps"], info["video_codec"],
             info["audio_codec"], info["audio_tracks"], info["start_tc"], shot_date, media_id))


def step_thumbs(con, media_id, ctx, progress):
    m = _media(con, media_id)
    if not m["width"]:
        return  # fichier audio seul
    src = _path(con, media_id)
    duration = m["duration_ms"] or 0
    every = max(2, ctx.settings.thumbs_every_s) * 1000
    times = list(range(min(1000, duration // 2), max(duration, 1), every))[:120] or [0]
    out_dir = data_root() / "cache" / "thumbs" / str(media_id)
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for i, ts in enumerate(times):
        dst = out_dir / f"{ts:010d}.jpg"
        try:
            ffmpeg.thumbnail(src, ts, dst)
            if dst.exists():
                rows.append((media_id, ts, str(dst)))
        except ffmpeg.FFmpegError:
            pass  # image illisible ponctuelle : on continue
        progress((i + 1) / len(times))
    if not rows:
        raise StepError("Impossible d'extraire des vignettes.")
    with Tx(con):
        con.execute("DELETE FROM thumbnails WHERE media_id=?", (media_id,))
        con.executemany("INSERT INTO thumbnails(media_id, ts_ms, path) VALUES (?,?,?)", rows)


def step_transcribe(con, media_id, ctx, progress):
    m = _media(con, media_id)
    if not m["audio_tracks"]:
        return
    src = _path(con, media_id)
    wav = data_root() / "cache" / "audio" / f"{media_id}.wav"
    try:
        ffmpeg.extract_audio(src, wav)
        progress(0.02)
        with Tx(con):
            con.execute("DELETE FROM transcript_segments WHERE media_id=? AND edited=0", (media_id,))
            kept = con.execute("SELECT COUNT(*) FROM transcript_segments WHERE media_id=?",
                               (media_id,)).fetchone()[0]
        if kept:  # des corrections manuelles existent : on ne les écrase pas
            return
        lang = None if ctx.settings.language == "auto" else ctx.settings.language
        langs = Counter()
        while True:
            try:
                for seg in ctx.transcriber.transcribe(wav, m["duration_ms"], lang,
                                                      on_progress=lambda p: progress(0.02 + 0.98 * p)):
                    langs[seg.lang] += 1
                    with Tx(con):
                        cur = con.execute(
                            "INSERT INTO transcript_segments(media_id, start_ms, end_ms, lang, text, confidence) "
                            "VALUES (?,?,?,?,?,?)",
                            (media_id, seg.start_ms, seg.end_ms, seg.lang, seg.text, seg.confidence))
                        con.executemany(
                            "INSERT INTO transcript_words(segment_id, start_ms, end_ms, word, prob) "
                            "VALUES (?,?,?,?,?)",
                            [(cur.lastrowid, w.start_ms, w.end_ms, w.word, w.prob) for w in seg.words])
                break
            except Exception as exc:
                if not (_GPU_ERROR.search(str(exc)) and ctx.fall_back_to_cpu(str(exc))):
                    raise
                # on recommence la vidéo sur processeur (segments partiels effacés)
                langs.clear()
                with Tx(con):
                    con.execute("DELETE FROM transcript_segments WHERE media_id=? AND edited=0", (media_id,))
        if langs:
            with Tx(con):
                con.execute("UPDATE media SET language=COALESCE(language, ?) WHERE id=?",
                            (langs.most_common(1)[0][0], media_id))
    finally:
        wav.unlink(missing_ok=True)


def step_visual(con, media_id, ctx, progress):
    """Analyses optionnelles des images, en une seule passe de décodage : une image toutes les N secondes sert
    aux vecteurs SigLIP 2 (recherche « voir: … »), aux visages (personnalités) et à la lecture du texte à
    l'écran (bandeaux, titres, panneaux)."""
    import numpy as np

    m = _media(con, media_id)
    scenes, faces, ocr = bool(m["analyze_scenes"]), bool(m["analyze_faces"]), bool(m["analyze_ocr"])
    if not (scenes or faces or ocr) or not m["width"]:
        return
    src = _path(con, media_id)
    every = max(1, int(ctx.settings.frame_every_s))
    # texte à l'écran : 960 px de large pour lire les bandeaux (les autres analyses réduisent elles-mêmes)
    width, height = ffmpeg.output_size(m["width"], m["height"], 960 if ocr else 640)
    embedder = ctx.embedder if scenes else None
    analyzer = ctx.faces if faces else None
    reader = ctx.ocr if ocr else None
    thumb_dir = data_root() / "cache" / "thumbs" / str(media_id)
    thumb_dir.mkdir(parents=True, exist_ok=True)
    with Tx(con):
        if scenes:
            con.execute("DELETE FROM frame_vectors WHERE media_id=?", (media_id,))
            con.execute("DELETE FROM thumbnails WHERE media_id=? AND path LIKE '%vis_%'", (media_id,))
        if faces:
            con.execute("DELETE FROM faces WHERE media_id=?", (media_id,))
        if ocr:
            con.execute("DELETE FROM screen_text WHERE media_id=?", (media_id,))
    expected = max(1, (m["duration_ms"] or 0) // (every * 1000) + 1)
    pending: list = []          # (ts, image) en attente d'encodage SigLIP
    face_rows: list = []
    last = [None]               # dernier vecteur conservé (images quasi identiques ignorées)
    ocr_every = max(every, int(ctx.settings.ocr_every_s)) * 1000
    tracker = None
    if reader is not None:
        from ..ai.ocr import ScreenTextTracker

        tracker = ScreenTextTracker(ocr_every)
    last_ocr = -10**9

    def flush_vectors():
        if not pending:
            return
        import cv2

        vecs = embedder.images([img for _, img in pending])
        rows, thumbs = [], []
        for (ts, img), v in zip(pending, vecs):
            if last[0] is not None and float(v @ last[0]) > 0.95:
                continue        # plan fixe : rien de nouveau à indexer
            last[0] = v
            rows.append((media_id, ts, embedder.name, v.astype(np.float16).tobytes()))
            # vignette exacte du plan retenu : c'est elle qu'affichent les résultats « image »
            small = cv2.resize(img, (320, max(2, img.shape[0] * 320 // img.shape[1])), interpolation=cv2.INTER_AREA)
            ok, buf = cv2.imencode(".jpg", cv2.cvtColor(small, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 80])
            if ok:
                path = thumb_dir / f"vis_{ts:010d}.jpg"
                buf.tofile(str(path))
                thumbs.append((media_id, ts, str(path)))
        with Tx(con):
            con.executemany("INSERT INTO frame_vectors(media_id, ts_ms, model, vec) VALUES (?,?,?,?)", rows)
            con.executemany("INSERT INTO thumbnails(media_id, ts_ms, path) VALUES (?,?,?)", thumbs)
        pending.clear()

    def flush_faces():
        if face_rows:
            with Tx(con):
                con.executemany("INSERT INTO faces(media_id, ts_ms, x, y, w, h, score, vec) VALUES (?,?,?,?,?,?,?,?)",
                                face_rows)
            face_rows.clear()

    for i, (ts, img) in enumerate(ffmpeg.iter_frames(src, every, width, height)):
        if analyzer is not None:
            for f in analyzer.analyze(img):
                face_rows.append((media_id, ts, *f.box, f.score, f.vec.astype(np.float32).tobytes()))
            if len(face_rows) >= 200:
                flush_faces()
        if embedder is not None:
            pending.append((ts, img))
            if len(pending) >= 16:
                flush_vectors()
        if reader is not None and ts - last_ocr >= ocr_every:
            tracker.add(ts, reader.read(img))
            last_ocr = ts
        progress(min(0.99, (i + 1) / expected))
    if embedder is not None:
        flush_vectors()
    flush_faces()
    if tracker is not None:
        from ..ai.ocr import normalize

        rows = [(media_id, o["start"], o["end"], o["text"], normalize(o["text"]), *o["box"], o["score"])
                for o in tracker.finish()]
        with Tx(con):
            con.executemany("INSERT INTO screen_text(media_id, start_ms, end_ms, text, norm, x, y, w, h, score) "
                            "VALUES (?,?,?,?,?,?,?,?,?,?)", rows)


def step_voices(con, media_id, ctx, progress):
    """Intervenants (option) : signature vocale de chaque passage transcrit, puis regroupement des passages
    par voix (« Intervenant 1, 2… »). Les voix des personnalités sont reconnues à la recherche."""
    import numpy as np

    from ..ai.transcriber import load_wav_16k_mono
    from ..ai.voice import SAMPLE_RATE, cluster_speakers

    m = _media(con, media_id)
    if not m["analyze_voices"] or not m["audio_tracks"]:
        return
    segs = con.execute("SELECT id, start_ms, end_ms FROM transcript_segments WHERE media_id=? ORDER BY start_ms",
                       (media_id,)).fetchall()
    with Tx(con):
        con.execute("DELETE FROM segment_voices WHERE media_id=?", (media_id,))
    if not segs:
        return
    src = _path(con, media_id)
    wav = data_root() / "cache" / "audio" / f"{media_id}_voices.wav"
    try:
        ffmpeg.extract_audio(src, wav)
        audio = load_wav_16k_mono(wav)
    finally:
        wav.unlink(missing_ok=True)
    progress(0.05)
    embedder = ctx.voice
    ids, vecs, durs = [], [], []
    for i, s in enumerate(segs):
        a = audio[int(s["start_ms"] * SAMPLE_RATE / 1000):int(s["end_ms"] * SAMPLE_RATE / 1000)]
        if len(a) >= SAMPLE_RATE // 2:                       # moins d'une demi-seconde : pas de signature fiable
            ids.append(s["id"])
            vecs.append(embedder.embed(a))
            durs.append(len(a) / SAMPLE_RATE)
        progress(0.05 + 0.9 * (i + 1) / len(segs))
    if not ids:
        return
    labels = cluster_speakers(np.stack(vecs), np.array(durs), ctx.settings.speaker_threshold)
    with Tx(con):
        con.executemany("INSERT INTO segment_voices(segment_id, media_id, speaker, vec) VALUES (?,?,?,?)",
                        [(sid, media_id, int(lab) + 1, v.astype(np.float16).tobytes())
                         for sid, lab, v in zip(ids, labels, vecs)])


def step_finalize(con, media_id, ctx, progress):
    with Tx(con):
        con.execute("UPDATE media SET status='indexed' WHERE id=?", (media_id,))


STEPS: dict[str, Callable] = {
    "probe": step_probe,
    "thumbs": step_thumbs,
    "transcribe": step_transcribe,
    "visual": step_visual,
    "voices": step_voices,
    "finalize": step_finalize,
}


def throttled(con: sqlite3.Connection, job_id: int, interval: float = 1.0):
    """Callback de progression qui n'écrit en base qu'une fois par seconde."""
    from .jobs import set_progress

    last = [0.0]

    def cb(p: float):
        now = time.monotonic()
        if now - last[0] >= interval or p >= 1:
            last[0] = now
            set_progress(con, job_id, p)

    return cb

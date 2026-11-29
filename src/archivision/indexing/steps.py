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
                    f"pour le premier téléchargement, ou copiez le modèle dans {models}\\faster-whisper-{name}"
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


def step_finalize(con, media_id, ctx, progress):
    with Tx(con):
        con.execute("UPDATE media SET status='indexed' WHERE id=?", (media_id,))


STEPS: dict[str, Callable] = {
    "probe": step_probe,
    "thumbs": step_thumbs,
    "transcribe": step_transcribe,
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

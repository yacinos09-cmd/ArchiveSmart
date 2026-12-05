"""Personnalités : fiches, photos de référence, recherche de leurs apparitions dans les vidéos."""
from __future__ import annotations

import json
import shutil
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..config import Settings, data_root
from ..infra import ffmpeg
from ..infra.db import Tx
from .auth_service import AuthError, Session, audit
from .authorization import require
from .library_service import resolve_media_path
from .visual_search import face_analyzer, face_moments, speaker_profiles, voice_embedder, voice_moments

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}
AUDIO_EXTENSIONS = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma", ".aiff", ".aif"}


@dataclass
class PersonHit:
    media_id: int
    title: str
    file_name: str
    start_ms: int
    end_ms: int
    score: float            # similarité du meilleur visage (SFace) ou de la voix (CAM++)
    n_frames: int           # images (visage) ou passages (voix)
    best_ts: int
    face_id: int | None     # visage trouvé (None pour une reconnaissance par la voix)
    project: str | None = None
    shot_date: str | None = None
    source: str = "visage"  # « visage » ou « voix »


class PersonService:
    def __init__(self, con: sqlite3.Connection, session: Session):
        self.con = con
        self.s = session

    # ---------- Fiches ----------
    def list_persons(self) -> list[sqlite3.Row]:
        require(self.s, "faces.search")
        return self.con.execute(
            """SELECT p.*, (SELECT COUNT(*) FROM person_photos ph WHERE ph.person_id=p.id) AS n_photos
               FROM persons p ORDER BY p.name COLLATE NOCASE""").fetchall()

    def get(self, person_id: int) -> sqlite3.Row | None:
        require(self.s, "faces.search")
        return self.con.execute("SELECT * FROM persons WHERE id=?", (person_id,)).fetchone()

    def create(self, name: str, description: str = "") -> int:
        require(self.s, "faces.manage")
        name = name.strip()
        if not name:
            raise AuthError("Le nom est obligatoire.")
        try:
            with Tx(self.con):
                cur = self.con.execute("INSERT INTO persons(name, description, created_by) VALUES (?,?,?)",
                                       (name, description.strip() or None, self.s.user_id))
                audit(self.con, self.s, "person.created", name)
        except sqlite3.IntegrityError:
            raise AuthError(f"La personnalité « {name} » existe déjà.") from None
        return cur.lastrowid

    def update(self, person_id: int, name: str, description: str) -> None:
        require(self.s, "faces.manage")
        try:
            with Tx(self.con):
                self.con.execute("UPDATE persons SET name=?, description=? WHERE id=?",
                                 (name.strip(), description.strip() or None, person_id))
                audit(self.con, self.s, "person.updated", name)
        except sqlite3.IntegrityError:
            raise AuthError(f"La personnalité « {name} » existe déjà.") from None

    def delete(self, person_id: int) -> None:
        require(self.s, "faces.manage")
        row = self.con.execute("SELECT name FROM persons WHERE id=?", (person_id,)).fetchone()
        with Tx(self.con):
            self.con.execute("DELETE FROM persons WHERE id=?", (person_id,))
            audit(self.con, self.s, "person.deleted", row["name"] if row else str(person_id))
        shutil.rmtree(data_root() / "persons" / str(person_id), ignore_errors=True)

    # ---------- Photos de référence ----------
    def photos(self, person_id: int) -> list[sqlite3.Row]:
        require(self.s, "faces.search")
        return self.con.execute("SELECT id, path, added_at FROM person_photos WHERE person_id=? ORDER BY id",
                                (person_id,)).fetchall()

    def add_photo(self, person_id: int, src: str | Path) -> int:
        """Copie la photo dans la bibliothèque et enregistre la signature du visage principal."""
        require(self.s, "faces.manage")
        src = Path(src)
        if src.suffix.lower() not in IMAGE_EXTENSIONS:
            raise ValueError(f"Format non pris en charge : {src.name} (JPG, PNG, BMP, WEBP, TIFF).")
        face = face_analyzer().reference(src)
        folder = data_root() / "persons" / str(person_id)
        folder.mkdir(parents=True, exist_ok=True)
        dst = folder / f"{uuid.uuid4().hex[:12]}{src.suffix.lower()}"
        shutil.copyfile(src, dst)
        with Tx(self.con):
            cur = self.con.execute("INSERT INTO person_photos(person_id, path, vec) VALUES (?,?,?)",
                                   (person_id, str(dst), face.vec.astype(np.float32).tobytes()))
            audit(self.con, self.s, "person.photo_added", str(person_id), src.name)
        return cur.lastrowid

    def remove_photo(self, photo_id: int) -> None:
        require(self.s, "faces.manage")
        row = self.con.execute("SELECT person_id, path FROM person_photos WHERE id=?", (photo_id,)).fetchone()
        if row is None:
            return
        with Tx(self.con):
            self.con.execute("DELETE FROM person_photos WHERE id=?", (photo_id,))
            audit(self.con, self.s, "person.photo_removed", str(row["person_id"]))
        Path(row["path"]).unlink(missing_ok=True)

    def reference_vectors(self, person_ids: list[int]) -> np.ndarray:
        if not person_ids:
            return np.zeros((0, 128), np.float32)
        q = ",".join("?" * len(person_ids))
        rows = self.con.execute(f"SELECT vec FROM person_photos WHERE person_id IN ({q})", person_ids).fetchall()
        if not rows:
            return np.zeros((0, 128), np.float32)
        return np.stack([np.frombuffer(r[0], np.float32) for r in rows])

    def find_ids(self, name_query: str) -> list[int]:
        return [r[0] for r in self.con.execute("SELECT id FROM persons WHERE name LIKE ?", (f"%{name_query}%",))]

    # ---------- Voix de référence ----------
    def voices(self, person_id: int) -> list[sqlite3.Row]:
        require(self.s, "faces.search")
        return self.con.execute("SELECT id, label, added_at FROM person_voices WHERE person_id=? ORDER BY id",
                                (person_id,)).fetchall()

    def _add_voice(self, person_id: int, label: str, vec: np.ndarray) -> int:
        with Tx(self.con):
            cur = self.con.execute("INSERT INTO person_voices(person_id, label, vec) VALUES (?,?,?)",
                                   (person_id, label, vec.astype(np.float32).tobytes()))
            audit(self.con, self.s, "person.voice_added", str(person_id), label)
        return cur.lastrowid

    def add_voice_file(self, person_id: int, src: str | Path, start_s: float = 0, duration_s: float = 60) -> int:
        """Échantillon de voix depuis un enregistrement (audio ou vidéo) où la personnalité parle seule."""
        import tempfile

        from ..ai.transcriber import load_wav_16k_mono

        require(self.s, "faces.manage")
        src = Path(src)
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "voix.wav"
            try:
                ffmpeg.extract_audio(src, wav, start_s=start_s, duration_s=duration_s)
            except ffmpeg.FFmpegError as exc:
                raise ValueError(f"Aucune piste audio lisible dans « {src.name} » ({exc}).") from None
            audio = load_wav_16k_mono(wav)
        if len(audio) < 16000 * 2:
            raise ValueError(f"« {src.name} » : enregistrement trop court (2 secondes de parole au minimum).")
        return self._add_voice(person_id, src.name, voice_embedder().embed(audio, max_s=duration_s))

    def add_voice_from_speaker(self, person_id: int, media_id: int, speaker: int) -> int:
        """« Cette voix est celle de… » : la signature moyenne d'un intervenant d'une vidéo devient une référence."""
        require(self.s, "faces.manage")
        prof = speaker_profiles(self.con, media_id).get(speaker)
        if prof is None:
            raise ValueError("Cet intervenant n'a pas de signature vocale (analyse des voix non faite).")
        title = self.con.execute("SELECT IFNULL(title, file_name) FROM media WHERE id=?", (media_id,)).fetchone()[0]
        return self._add_voice(person_id, f"{title} — Intervenant {speaker}", prof)

    def remove_voice(self, voice_id: int) -> None:
        require(self.s, "faces.manage")
        row = self.con.execute("SELECT person_id, label FROM person_voices WHERE id=?", (voice_id,)).fetchone()
        if row:
            with Tx(self.con):
                self.con.execute("DELETE FROM person_voices WHERE id=?", (voice_id,))
                audit(self.con, self.s, "person.voice_removed", str(row["person_id"]), row["label"])

    def voice_vectors(self, person_ids: list[int]) -> np.ndarray:
        if not person_ids:
            return np.zeros((0, 1), np.float32)
        q = ",".join("?" * len(person_ids))
        rows = self.con.execute(f"SELECT vec FROM person_voices WHERE person_id IN ({q})", person_ids).fetchall()
        if not rows:
            return np.zeros((0, 1), np.float32)
        return np.stack([np.frombuffer(r[0], np.float32) for r in rows])

    def speaker_names(self, media_id: int) -> dict[int, tuple[str, float]]:
        """Intervenants d'une vidéo reconnus comme une personnalité (voix) : {n° intervenant: (nom, similarité)}."""
        profiles = speaker_profiles(self.con, media_id)
        if not profiles or not self.s.can("faces.search"):
            return {}
        thr = Settings.load().voice_threshold
        out: dict[int, tuple[str, float]] = {}
        refs = self.con.execute("SELECT p.name, v.vec FROM person_voices v JOIN persons p ON p.id=v.person_id").fetchall()
        for spk, prof in profiles.items():
            best = max(((name, float(np.frombuffer(vec, np.float32) @ prof)) for name, vec in refs
                        if len(vec) == prof.size * 4), key=lambda x: x[1], default=None)
            if best and best[1] >= thr:
                out[spk] = best
        return out

    # ---------- Recherche ----------
    def search(self, person_id: int, threshold: float | None = None, filters_sql: str = "",
               filters_args: tuple = (), media_id: int | None = None, log: bool = True,
               voice_threshold: float | None = None) -> list[PersonHit]:
        """Apparitions d'une personnalité : par son visage (photos) et par sa voix (échantillons)."""
        require(self.s, "faces.search")
        settings = Settings.load()
        thr = settings.face_threshold if threshold is None else threshold
        vthr = settings.voice_threshold if voice_threshold is None else voice_threshold
        refs = self.reference_vectors([person_id])
        vrefs = self.voice_vectors([person_id])
        if len(refs) == 0 and len(vrefs) == 0:
            raise ValueError("Ajoutez d'abord au moins une photo ou un échantillon de voix à cette personnalité.")
        found = []
        if len(refs):
            found += [(m, "visage") for m in face_moments(self.con, self.s, refs, thr, settings.frame_every_s * 1000,
                                                          filters_sql, filters_args, media_id)]
        if len(vrefs):
            found += [(m, "voix") for m in voice_moments(self.con, self.s, vrefs, vthr, filters_sql, filters_args,
                                                         media_id)]
        if log:
            name = self.con.execute("SELECT name FROM persons WHERE id=?", (person_id,)).fetchone()
            n_v = sum(1 for _, s in found if s == "voix")
            with Tx(self.con):
                audit(self.con, self.s, "person.search", name[0] if name else str(person_id),
                      f"{len(found) - n_v} moment(s) visage (seuil {thr:.2f}), {n_v} moment(s) voix "
                      f"(seuil {vthr:.2f})")
        meta = {r["id"]: r for r in self.con.execute(
            "SELECT id, title, file_name, project, shot_date FROM media WHERE id IN (SELECT value FROM json_each(?))",
            (json.dumps(sorted({m.media_id for m, _ in found})),))}
        hits = [PersonHit(m.media_id, meta[m.media_id]["title"] or meta[m.media_id]["file_name"],
                          meta[m.media_id]["file_name"], m.start_ms, m.end_ms, m.score, m.n, m.best_ts,
                          m.best_id if src == "visage" else None, meta[m.media_id]["project"],
                          meta[m.media_id]["shot_date"], src)
                for m, src in found if m.media_id in meta]
        hits.sort(key=lambda h: (h.title.lower(), h.start_ms))
        return hits

    def face_crop(self, face_id: int) -> Path | None:
        """Vignette du visage trouvé (créée à la demande, gardée en cache)."""
        dst = data_root() / "cache" / "faces" / f"{face_id}.jpg"
        if dst.exists():
            return dst
        row = self.con.execute("SELECT media_id, ts_ms, x, y, w, h FROM faces WHERE id=?", (face_id,)).fetchone()
        if row is None:
            return None
        src = resolve_media_path(self.con, row["media_id"])
        if src is None:
            return None
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            ffmpeg.face_crop(src, row["ts_ms"], (row["x"], row["y"], row["w"], row["h"]), dst)
        except ffmpeg.FFmpegError:
            return None
        return dst if dst.exists() else None

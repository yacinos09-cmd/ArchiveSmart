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
from .visual_search import face_analyzer, face_moments

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}


@dataclass
class PersonHit:
    media_id: int
    title: str
    file_name: str
    start_ms: int
    end_ms: int
    score: float            # similarité du meilleur visage (cosinus SFace)
    n_frames: int
    best_ts: int
    face_id: int
    project: str | None = None
    shot_date: str | None = None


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

    # ---------- Recherche ----------
    def search(self, person_id: int, threshold: float | None = None, filters_sql: str = "",
               filters_args: tuple = (), media_id: int | None = None, log: bool = True) -> list[PersonHit]:
        require(self.s, "faces.search")
        settings = Settings.load()
        thr = settings.face_threshold if threshold is None else threshold
        refs = self.reference_vectors([person_id])
        if len(refs) == 0:
            raise ValueError("Ajoutez d'abord au moins une photo de référence à cette personnalité.")
        moments = face_moments(self.con, self.s, refs, thr, settings.frame_every_s * 1000, filters_sql,
                               filters_args, media_id)
        if log:
            name = self.con.execute("SELECT name FROM persons WHERE id=?", (person_id,)).fetchone()
            with Tx(self.con):
                audit(self.con, self.s, "person.search", name[0] if name else str(person_id),
                      f"{len(moments)} moment(s), seuil {thr:.2f}")
        meta = {r["id"]: r for r in self.con.execute(
            "SELECT id, title, file_name, project, shot_date FROM media WHERE id IN (SELECT value FROM json_each(?))",
            (json.dumps(sorted({m.media_id for m in moments})),))}
        return [PersonHit(m.media_id, meta[m.media_id]["title"] or meta[m.media_id]["file_name"],
                          meta[m.media_id]["file_name"], m.start_ms, m.end_ms, m.score, m.n, m.best_ts, m.best_id,
                          meta[m.media_id]["project"], meta[m.media_id]["shot_date"])
                for m in moments if m.media_id in meta]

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

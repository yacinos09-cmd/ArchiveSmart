"""Dossiers suivis : à l'ouverture du logiciel, repère les nouvelles vidéos déposées dans les dossiers déjà
importés (disque local, disque externe, partage réseau) et propose de les indexer."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from ..infra.db import Tx
from .auth_service import Session, audit
from .authorization import require
from .library_service import ImportReport, LibraryService, resolve_volume_path, volume_id_for

OPTION_KEYS = ("analyze_scenes", "analyze_faces", "analyze_ocr", "analyze_voices")
META_KEYS = ("project", "location")


@dataclass
class NewVideo:
    folder_id: int
    path: Path
    volume_id: int
    rel_path: str
    size: int
    label: str = ""          # chemin dans le dossier suivi (sous-dossier/fichier.mp4)


@dataclass
class ScanResult:
    new: list[NewVideo] = field(default_factory=list)
    unreachable: list[str] = field(default_factory=list)     # dossiers introuvables (disque débranché, réseau…)
    folders: int = 0

    def by_folder(self) -> dict[int, list[NewVideo]]:
        out: dict[int, list[NewVideo]] = {}
        for v in self.new:
            out.setdefault(v.folder_id, []).append(v)
        return out


class WatchService:
    def __init__(self, con: sqlite3.Connection, session: Session):
        self.con = con
        self.s = session

    # ---------- Gestion des dossiers ----------
    def add(self, folder: str | Path, collection_id: int | None = None, meta: dict | None = None,
            options: dict | None = None) -> int:
        require(self.s, "library.import")
        folder = Path(folder)
        if not folder.is_dir():
            raise ValueError(f"Dossier introuvable : {folder}")
        vid, rel = volume_id_for(self.con, folder)
        meta = {k: v for k, v in (meta or {}).items() if k in META_KEYS and v}
        options = {k: bool(v) for k, v in (options or {}).items() if k in OPTION_KEYS}
        with Tx(self.con):
            self.con.execute(
                """INSERT INTO watched_folders(volume_id, rel_path, display_path, collection_id, meta, options,
                                               added_by, last_scan)
                   VALUES (?,?,?,?,?,?,?,datetime('now'))
                   ON CONFLICT(volume_id, rel_path) DO UPDATE SET display_path=excluded.display_path,
                     collection_id=excluded.collection_id, meta=excluded.meta, options=excluded.options""",
                (vid, rel, str(folder), collection_id, json.dumps(meta), json.dumps(options), self.s.user_id))
            fid = self.con.execute("SELECT id FROM watched_folders WHERE volume_id=? AND rel_path=?",
                                   (vid, rel)).fetchone()[0]
            audit(self.con, self.s, "folder.watched", str(fid), str(folder))
        return fid

    def list_folders(self) -> list[sqlite3.Row]:
        require(self.s, "library.import")
        return self.con.execute(
            """SELECT w.*, c.name AS collection_name FROM watched_folders w
               LEFT JOIN collections c ON c.id = w.collection_id ORDER BY w.display_path COLLATE NOCASE""").fetchall()

    def remove(self, folder_id: int) -> None:
        require(self.s, "library.import")
        row = self.con.execute("SELECT display_path FROM watched_folders WHERE id=?", (folder_id,)).fetchone()
        with Tx(self.con):
            self.con.execute("DELETE FROM watched_folders WHERE id=?", (folder_id,))
            audit(self.con, self.s, "folder.unwatched", str(folder_id), row[0] if row else "")

    def has_folders(self) -> bool:
        return bool(self.con.execute("SELECT 1 FROM watched_folders LIMIT 1").fetchone())

    # ---------- Recherche des nouvelles vidéos ----------
    def scan(self, reconnect: bool = True, progress=None) -> ScanResult:
        """Liste les vidéos des dossiers suivis absentes de la bibliothèque (sans lire leur contenu : rapide même
        sur un partage réseau). Les fichiers retirés ou ignorés ne sont pas reproposés."""
        require(self.s, "library.import")
        res = ScanResult()
        folders = self.list_folders()
        res.folders = len(folders)
        for i, w in enumerate(folders):
            if progress:
                progress(i, len(folders), w["display_path"])
            root = resolve_volume_path(self.con, w["volume_id"], w["rel_path"], reconnect=reconnect)
            if root is None or not root.is_dir():
                res.unreachable.append(w["display_path"])
                continue
            vrow = self.con.execute("SELECT last_root FROM volumes WHERE id=?", (w["volume_id"],)).fetchone()
            mount = Path(vrow[0])
            known = {r[0] for r in self.con.execute(
                "SELECT rel_path FROM media WHERE volume_id=? UNION SELECT rel_path FROM folder_skipped "
                "WHERE volume_id=?", (w["volume_id"], w["volume_id"]))}
            try:
                files = LibraryService.scan(root)
            except OSError:
                res.unreachable.append(w["display_path"])
                continue
            for f in files:
                try:
                    rel = str(f.resolve().relative_to(mount))
                    size = f.stat().st_size
                except (ValueError, OSError):
                    continue
                if rel not in known and size > 0:
                    try:
                        label = str(f.relative_to(root))
                    except ValueError:
                        label = f.name
                    res.new.append(NewVideo(w["id"], f, w["volume_id"], rel, size, label))
            with Tx(self.con):
                self.con.execute("UPDATE watched_folders SET last_scan=datetime('now') WHERE id=?", (w["id"],))
        return res

    # ---------- Décisions ----------
    def import_new(self, videos: list[NewVideo], progress=None) -> ImportReport:
        """Importe et indexe les nouvelles vidéos avec les réglages de leur dossier (collection, projet, lieu,
        analyses optionnelles choisis lors du premier import)."""
        require(self.s, "library.import")
        total = ImportReport(messages=[])
        by_folder: dict[int, list[NewVideo]] = {}
        for v in videos:
            by_folder.setdefault(v.folder_id, []).append(v)
        done = 0
        lib = LibraryService(self.con, self.s)
        for fid, vids in by_folder.items():
            w = self.con.execute("SELECT * FROM watched_folders WHERE id=?", (fid,)).fetchone()
            if w is None:
                continue
            options = {k: v for k, v in json.loads(w["options"] or "{}").items() if k in OPTION_KEYS}
            base = done

            def prog(i, n, name, base=base):
                if progress:
                    progress(base + i, len(videos), name)

            rep = lib.import_files([v.path for v in vids], w["collection_id"], json.loads(w["meta"] or "{}"),
                                   progress=prog, **options)
            done += len(vids)
            total.added += rep.added
            total.duplicates += rep.duplicates
            total.errors += rep.errors
            total.messages += rep.messages or []
        return total

    def ignore(self, videos: list[NewVideo]) -> None:
        """Ne plus proposer ces fichiers (ils restent sur le disque et peuvent toujours être importés à la main)."""
        require(self.s, "library.import")
        with Tx(self.con):
            self.con.executemany("INSERT OR IGNORE INTO folder_skipped(volume_id, rel_path, reason) "
                                 "VALUES (?,?,'ignored')", [(v.volume_id, v.rel_path) for v in videos])
            audit(self.con, self.s, "folder.ignored", None, f"{len(videos)} fichier(s)")


def human_size(n: int) -> str:
    x = float(n)
    for unit in ("o", "Ko", "Mo", "Go"):
        if x < 1024:
            return f"{x:.0f} {unit}" if unit == "o" else f"{x:.1f} {unit}"
        x /= 1024
    return f"{x:.1f} To"

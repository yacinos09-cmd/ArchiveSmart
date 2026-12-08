"""Bibliothèque : volumes (disques), import, métadonnées, tags, transcriptions."""
from __future__ import annotations

import hashlib
import os
import plistlib
import sqlite3
import subprocess
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from ..infra.db import Tx
from ..infra.ffmpeg import VIDEO_EXTENSIONS
from ..indexing import jobs as jobq
from .auth_service import Session, audit
from .authorization import PermissionDenied, can_write_media, require, require_media_visible, visible_media_sql

META_FIELDS = ("title", "shot_date", "location", "project", "notes", "collection_id", "sensitive", "language")
NO_COLLECTION = 0          # filtre « Sans collection » (les identifiants de collection commencent à 1)
UNKNOWN = -1               # filtre « Date inconnue » (année) ou « Mois inconnu » (mois)
MONTHS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
          "novembre", "décembre")
_YEAR_SQL = "(CASE WHEN m.shot_date GLOB '[0-9][0-9][0-9][0-9]*' THEN CAST(substr(m.shot_date, 1, 4) AS INTEGER) END)"
_MONTH_SQL = ("(CASE WHEN m.shot_date GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]*' AND CAST(substr(m.shot_date, 6, 2) "
              "AS INTEGER) BETWEEN 1 AND 12 THEN CAST(substr(m.shot_date, 6, 2) AS INTEGER) END)")


# ---------- Volumes ----------
def _windows_volume(root: str) -> tuple[str, str] | None:
    import ctypes

    serial = ctypes.c_uint32()
    label = ctypes.create_unicode_buffer(261)
    fs = ctypes.create_unicode_buffer(261)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(  # type: ignore[attr-defined]
        ctypes.c_wchar_p(root), label, 261, ctypes.byref(serial), None, None, fs, 261)
    if not ok:
        return None
    return f"{serial.value:08X}", label.value


@lru_cache(maxsize=256)
def _mac_volume(mount: str, dev: int = 0) -> tuple[str, str]:
    """macOS : identifiant stable d'un volume monté (UUID APFS/HFS/exFAT via diskutil), même renommé ou
    remonté (`dev` distingue deux disques montés tour à tour au même endroit). Le disque interne (« / ») a un
    identifiant fixe : l'UUID du volume système change à chaque mise à
    jour de macOS."""
    if mount == "/":
        return "MAC:ROOT", "Disque interne"
    try:
        out = subprocess.run(["diskutil", "info", "-plist", mount], capture_output=True, timeout=15,
                             stdin=subprocess.DEVNULL).stdout
        info = plistlib.loads(out) if out else {}
    except (OSError, subprocess.SubprocessError, plistlib.InvalidFileException, ValueError):
        info = {}
    label = info.get("VolumeName") or Path(mount).name
    uuid = info.get("VolumeUUID") or info.get("DiskUUID")
    if uuid:
        return f"UUID:{uuid}", label
    return f"MNT:{mount}", label          # partage réseau (SMB, AFP) : identifié par son point de montage


def volume_of(path: Path) -> tuple[str, str, Path]:
    """(identifiant stable du volume, libellé, racine de montage actuelle)."""
    path = path.resolve()
    if sys.platform == "win32":
        drive = path.drive
        if drive.startswith("\\\\"):           # partage réseau \\serveur\partage
            return f"UNC:{drive.lower()}", drive, Path(drive + "\\")
        root = drive + "\\"
        info = _windows_volume(root)
        if info:
            return info[0], info[1] or drive, Path(root)
        return f"DRIVE:{drive.upper()}", drive, Path(root)
    mount = path
    while not os.path.ismount(mount) and mount != mount.parent:
        mount = mount.parent
    if sys.platform == "darwin":
        from ..infra.network import mac_smb_mounts

        share = mac_smb_mounts().get(str(mount))
        if share:                              # partage SMB : identifié par « serveur/partage », où qu'il soit monté
            return f"SMB:{share}", share.split("/", 1)[1], mount
        try:
            dev = os.stat(mount).st_dev
        except OSError:
            dev = 0
        serial, label = _mac_volume(str(mount), dev)
        return serial, label, mount
    return f"MNT:{mount}", mount.name or str(mount), mount


def _available_roots() -> list[Path]:
    if sys.platform == "win32":
        import string

        return [Path(f"{c}:\\") for c in string.ascii_uppercase if os.path.exists(f"{c}:\\")]
    if sys.platform == "darwin":                # disques externes et partages : /Volumes/<nom>
        try:
            return [p for p in Path("/Volumes").iterdir() if p.is_dir() and not p.is_symlink()]
        except OSError:
            return []
    return []


def fingerprint(path: Path, chunk: int = 4 * 1024 * 1024) -> str:
    """Empreinte rapide : taille + BLAKE2b des 4 premiers et 4 derniers Mo (détecte les copies)."""
    size = path.stat().st_size
    h = hashlib.blake2b(digest_size=16)
    h.update(str(size).encode())
    with path.open("rb") as f:
        h.update(f.read(chunk))
        if size > 2 * chunk:
            f.seek(-chunk, os.SEEK_END)
            h.update(f.read(chunk))
    return h.hexdigest()


def resolve_volume_path(con: sqlite3.Connection, volume_id: int, rel_path: str,
                        reconnect: bool = False) -> Path | None:
    """Chemin absolu actuel de `rel_path` sur un volume : retrouve un disque externe remonté sous une autre
    lettre ou un autre nom ; avec `reconnect`, reconnecte un partage réseau déconnecté (identifiants mémorisés)."""
    row = con.execute("SELECT id, serial, last_root FROM volumes WHERE id=?", (volume_id,)).fetchone()
    if row is None:
        return None
    candidate = Path(row["last_root"]) / rel_path
    if candidate.exists():
        return candidate

    def found(mount: Path) -> Path | None:
        p = mount / rel_path
        if p.exists():
            con.execute("UPDATE volumes SET last_root=?, last_seen=datetime('now') WHERE id=?",
                        (str(mount), row["id"]))
            return p
        return None

    for root in _available_roots():
        serial, _label, mount = volume_of(root)
        if serial == row["serial"] and (p := found(mount)):
            return p
    if reconnect and row["serial"].startswith(("UNC:", "SMB:")):
        from ..infra.network import reconnect as net_reconnect

        mount = net_reconnect(row["serial"])
        if mount is not None:
            return found(mount)
    return None


def resolve_media_path(con: sqlite3.Connection, media_id: int, reconnect: bool = False) -> Path | None:
    """Chemin absolu actuel d'une vidéo ; retrouve un disque externe remonté sous une autre lettre."""
    row = con.execute("SELECT volume_id, rel_path FROM media WHERE id=?", (media_id,)).fetchone()
    if row is None:
        return None
    return resolve_volume_path(con, row["volume_id"], row["rel_path"], reconnect)


def volume_id_for(con: sqlite3.Connection, path: Path) -> tuple[int, str]:
    """(id du volume en base, chemin relatif) d'un fichier ou dossier ; enregistre le volume s'il est nouveau."""
    serial, label, mount = volume_of(path)
    with Tx(con):
        con.execute("""INSERT INTO volumes(serial, label, last_root, last_seen) VALUES (?,?,?,datetime('now'))
                       ON CONFLICT(serial) DO UPDATE SET last_root=excluded.last_root, last_seen=excluded.last_seen""",
                    (serial, label, str(mount)))
    vid = con.execute("SELECT id FROM volumes WHERE serial=?", (serial,)).fetchone()[0]
    rel = Path(path).resolve().relative_to(mount)
    return vid, ("" if str(rel) == "." else str(rel))


@dataclass
class ImportReport:
    added: int = 0
    duplicates: int = 0
    errors: int = 0
    messages: list[str] | None = None


class LibraryService:
    def __init__(self, con: sqlite3.Connection, session: Session):
        self.con = con
        self.s = session

    # ---------- Import ----------
    @staticmethod
    def scan(folder: str | Path) -> list[Path]:
        out = []
        for dirpath, dirnames, filenames in os.walk(folder):
            dirnames[:] = [d for d in dirnames if not d.startswith((".", "$"))]
            for name in filenames:
                if Path(name).suffix.lower() in VIDEO_EXTENSIONS and not name.startswith("._"):
                    out.append(Path(dirpath) / name)
        return sorted(out)

    def import_files(self, files: list[Path], collection_id: int | None = None, meta: dict | None = None,
                     progress=None, analyze_scenes: bool = False, analyze_faces: bool = False,
                     analyze_ocr: bool = False, analyze_voices: bool = False) -> ImportReport:
        require(self.s, "library.import")
        rep = ImportReport(messages=[])
        meta = {k: v for k, v in (meta or {}).items() if k in META_FIELDS and v not in (None, "")}
        for i, f in enumerate(files):
            if progress:
                progress(i, len(files), f.name)
            try:
                vid, rel = volume_id_for(self.con, f)
                fp = fingerprint(f)
                if self.con.execute("SELECT 1 FROM media WHERE fingerprint=? OR (volume_id=? AND rel_path=?)",
                                    (fp, vid, rel)).fetchone():
                    rep.duplicates += 1
                    with Tx(self.con):          # copie d'une vidéo déjà connue : ne plus la signaler comme nouvelle
                        self.con.execute("INSERT OR IGNORE INTO folder_skipped(volume_id, rel_path, reason) "
                                         "VALUES (?,?,'duplicate')", (vid, rel))
                    continue
                with Tx(self.con):
                    self.con.execute("DELETE FROM folder_skipped WHERE volume_id=? AND rel_path=?", (vid, rel))
                    cols = ["volume_id", "rel_path", "file_name", "size_bytes", "fingerprint", "collection_id",
                            "added_by", "title", "analyze_scenes", "analyze_faces", "analyze_ocr",
                            "analyze_voices"] + \
                           [k for k in meta if k not in ("collection_id", "title")]
                    vals = [vid, rel, f.name, f.stat().st_size, fp, collection_id or meta.get("collection_id"),
                            self.s.user_id, meta.get("title") or f.stem, int(analyze_scenes), int(analyze_faces),
                            int(analyze_ocr), int(analyze_voices)] + \
                           [meta[k] for k in meta if k not in ("collection_id", "title")]
                    cur = self.con.execute(
                        f"INSERT INTO media({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", vals)
                    jobq.enqueue_pipeline(self.con, cur.lastrowid)
                rep.added += 1
            except Exception as exc:  # un fichier illisible ne bloque pas l'import
                rep.errors += 1
                rep.messages.append(f"{f}: {exc}")
        with Tx(self.con):
            audit(self.con, self.s, "library.import", None,
                  f"ajoutés={rep.added} doublons={rep.duplicates} erreurs={rep.errors}")
        return rep

    # ---------- Lecture ----------
    def tree(self) -> list[dict]:
        """Arborescence de la bibliothèque : collection → année de tournage → mois, avec le nombre de vidéos
        visibles. [{id, name, n, years: [{year, n, months: [{month, n}]}]}] ; collection « Sans collection »
        (id NO_COLLECTION) en dernier, année/mois None = inconnus."""
        require(self.s, "library.view")
        clause, params = visible_media_sql(self.con, self.s, "m")
        rows = self.con.execute(
            f"""SELECT m.collection_id AS cid, c.name AS cname, {_YEAR_SQL} AS y, {_MONTH_SQL} AS mo, COUNT(*) AS n
                FROM media m LEFT JOIN collections c ON c.id = m.collection_id WHERE {clause}
                GROUP BY cid, y, mo""", params).fetchall()
        colls: dict[int, dict] = {}
        for r in rows:
            cid = r["cid"] if r["cid"] is not None else NO_COLLECTION
            c = colls.setdefault(cid, {"id": cid, "name": r["cname"] or "Sans collection", "n": 0, "years": {}})
            c["n"] += r["n"]
            y = c["years"].setdefault(r["y"], {"year": r["y"], "n": 0, "months": {}})
            y["n"] += r["n"]
            mo = y["months"].setdefault(r["mo"], {"month": r["mo"], "n": 0})
            mo["n"] += r["n"]
        # collections encore vides : visibles si elles ne sont pas restreintes (ou pour un administrateur)
        for r in self.con.execute("SELECT id, name, restricted FROM collections"):
            if r["id"] not in colls and (not r["restricted"] or self.s.is_admin):
                colls[r["id"]] = {"id": r["id"], "name": r["name"], "n": 0, "years": {}}
        out = []
        for c in sorted(colls.values(), key=lambda c: (c["id"] == NO_COLLECTION, c["name"].lower())):
            years = sorted(c["years"].values(), key=lambda y: (y["year"] is None, -(y["year"] or 0)))
            for y in years:
                y["months"] = sorted(y["months"].values(), key=lambda m: (m["month"] is None, m["month"] or 0))
            c["years"] = years
            out.append(c)
        return out

    def list_media(self, text: str = "", collection_id: int | None = None, status: str | None = None,
                   limit: int = 5000, year: int | None = None, month: int | None = None) -> list[sqlite3.Row]:
        """collection_id : None = toutes, NO_COLLECTION = sans collection ; year / month : None = tous,
        UNKNOWN = date (ou mois) inconnue."""
        require(self.s, "library.view")
        clause, params = visible_media_sql(self.con, self.s, "m")
        sql = f"""SELECT m.*, c.name AS collection_name,
                    (SELECT path FROM thumbnails t WHERE t.media_id=m.id ORDER BY ts_ms LIMIT 1) AS thumb
                  FROM media m LEFT JOIN collections c ON c.id=m.collection_id WHERE {clause}"""
        args: list = list(params)
        if text:
            sql += """ AND (m.title LIKE ? OR m.file_name LIKE ? OR IFNULL(m.project,'') LIKE ?
                       OR IFNULL(m.location,'') LIKE ? OR IFNULL(m.notes,'') LIKE ?)"""
            args += [f"%{text}%"] * 5
        if collection_id == NO_COLLECTION:
            sql += " AND m.collection_id IS NULL"
        elif collection_id is not None:
            sql += " AND m.collection_id=?"
            args.append(collection_id)
        if year == UNKNOWN:
            sql += f" AND {_YEAR_SQL} IS NULL"
        elif year is not None:
            sql += f" AND {_YEAR_SQL}=?"
            args.append(int(year))
        if month == UNKNOWN:
            sql += f" AND {_MONTH_SQL} IS NULL"
        elif month is not None:
            sql += f" AND {_MONTH_SQL}=?"
            args.append(int(month))
        if status:
            sql += " AND m.status=?"
            args.append(status)
        sql += " ORDER BY m.shot_date IS NULL, m.shot_date DESC, m.added_at DESC, m.id DESC LIMIT ?"
        args.append(limit)
        return self.con.execute(sql, args).fetchall()

    def get_media(self, media_id: int) -> sqlite3.Row:
        require_media_visible(self.con, self.s, media_id)
        return self.con.execute(
            """SELECT m.*, c.name AS collection_name FROM media m
               LEFT JOIN collections c ON c.id=m.collection_id WHERE m.id=?""", (media_id,)).fetchone()

    def media_path(self, media_id: int) -> Path | None:
        require(self.s, "media.play")
        require_media_visible(self.con, self.s, media_id)
        return resolve_media_path(self.con, media_id, reconnect=True)

    def segments(self, media_id: int) -> list[sqlite3.Row]:
        require_media_visible(self.con, self.s, media_id)
        return self.con.execute(
            "SELECT * FROM transcript_segments WHERE media_id=? ORDER BY start_ms", (media_id,)).fetchall()

    def thumbnails(self, media_id: int) -> list[sqlite3.Row]:
        require_media_visible(self.con, self.s, media_id)
        return self.con.execute("SELECT * FROM thumbnails WHERE media_id=? ORDER BY ts_ms", (media_id,)).fetchall()

    def tags(self, media_id: int) -> list[str]:
        require_media_visible(self.con, self.s, media_id)
        return [r[0] for r in self.con.execute(
            "SELECT t.name FROM media_tags mt JOIN tags t ON t.id=mt.tag_id WHERE mt.media_id=? ORDER BY t.name",
            (media_id,))]

    # ---------- Écriture ----------
    def _require_write(self, media_id: int) -> None:
        if not can_write_media(self.con, self.s, media_id):
            raise PermissionDenied("meta.edit")

    def update_metadata(self, media_id: int, values: dict) -> None:
        self._require_write(media_id)
        values = {k: v for k, v in values.items() if k in META_FIELDS}
        if not values:
            return
        if "sensitive" in values and not self.s.can("media.view_sensitive"):
            values.pop("sensitive")
        with Tx(self.con):
            sets = ", ".join(f"{k}=?" for k in values)
            self.con.execute(f"UPDATE media SET {sets} WHERE id=?", (*values.values(), media_id))
            audit(self.con, self.s, "media.meta", str(media_id), ", ".join(values))

    def set_tags(self, media_id: int, names: list[str]) -> None:
        self._require_write(media_id)
        names = sorted({n.strip() for n in names if n.strip()}, key=str.lower)
        with Tx(self.con):
            self.con.execute("DELETE FROM media_tags WHERE media_id=? AND source='user'", (media_id,))
            for n in names:
                self.con.execute("INSERT OR IGNORE INTO tags(name) VALUES (?)", (n,))
                tid = self.con.execute("SELECT id FROM tags WHERE name=?", (n,)).fetchone()[0]
                self.con.execute("INSERT OR IGNORE INTO media_tags(media_id, tag_id, source) VALUES (?,?,'user')",
                                 (media_id, tid))

    def edit_segment(self, segment_id: int, text: str) -> None:
        require(self.s, "transcript.edit")
        row = self.con.execute("SELECT media_id, text FROM transcript_segments WHERE id=?", (segment_id,)).fetchone()
        if row is None:
            return
        self._require_write(row["media_id"])
        with Tx(self.con):
            self.con.execute("UPDATE transcript_segments SET text=?, edited=1 WHERE id=?", (text.strip(), segment_id))
            audit(self.con, self.s, "transcript.edit", str(segment_id), f"« {row['text'][:60]} » -> « {text[:60]} »")

    def remove_media(self, media_ids: list[int]) -> None:
        """Retire de la bibliothèque (le fichier vidéo n'est jamais supprimé du disque)."""
        require(self.s, "library.delete")
        with Tx(self.con):
            for mid in media_ids:
                thumbs = [r[0] for r in self.con.execute("SELECT path FROM thumbnails WHERE media_id=?", (mid,))]
                # retirée volontairement : ne pas la reproposer comme « nouvelle vidéo » d'un dossier suivi
                self.con.execute("INSERT OR IGNORE INTO folder_skipped(volume_id, rel_path, reason) "
                                 "SELECT volume_id, rel_path, 'removed' FROM media WHERE id=?", (mid,))
                self.con.execute("DELETE FROM media WHERE id=?", (mid,))
                for t in thumbs:
                    try:
                        os.remove(t)
                    except OSError:
                        pass
            audit(self.con, self.s, "library.remove", ",".join(map(str, media_ids)))

    def request_visual(self, media_ids: list[int], scenes: bool, faces: bool, ocr: bool = False,
                       voices: bool = False) -> int:
        """Lance (ou relance) des analyses optionnelles sur des vidéos déjà importées : scènes, visages, texte à
        l'écran (passe d'images) et intervenants (voix). Renvoie le nombre de vidéos."""
        require(self.s, "jobs.manage")
        if not (scenes or faces or ocr or voices):
            return 0
        steps = (["visual"] if (scenes or faces or ocr) else []) + (["voices"] if voices else [])
        n = 0
        with Tx(self.con):
            for mid in media_ids:
                self.con.execute("UPDATE media SET analyze_scenes=MAX(analyze_scenes, ?), "
                                 "analyze_faces=MAX(analyze_faces, ?), analyze_ocr=MAX(analyze_ocr, ?), "
                                 "analyze_voices=MAX(analyze_voices, ?) WHERE id=?",
                                 (int(scenes), int(faces), int(ocr), int(voices), mid))
                jobq.enqueue_steps(self.con, mid, steps)
                n += 1
            audit(self.con, self.s, "visual.request", ",".join(map(str, media_ids)),
                  f"scenes={scenes} faces={faces} ocr={ocr} voices={voices}")
        return n

    def reindex(self, media_id: int) -> None:
        require(self.s, "jobs.manage")
        with Tx(self.con):
            jobq.enqueue_pipeline(self.con, media_id, reset=True)

    def collections(self) -> list[sqlite3.Row]:
        return self.con.execute("SELECT * FROM collections ORDER BY name").fetchall()

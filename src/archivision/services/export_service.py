"""Exports : extraits vidéo, sous-titres SRT/VTT, rapports CSV de résultats, copie de l'original."""
from __future__ import annotations

import csv
import shutil
import sqlite3
from pathlib import Path

from ..infra import ffmpeg
from ..infra.db import Tx
from .auth_service import Session, audit
from .authorization import require, require_media_visible
from .library_service import resolve_media_path


def fmt_tc(ms: int, sep: str = ",") -> str:
    h, rem = divmod(max(0, int(ms)), 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms_ = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms_:03d}"


def fmt_short(ms: int) -> str:
    """01:12:33.4 pour l'affichage."""
    h, rem = divmod(max(0, int(ms)), 3_600_000)
    m, rem = divmod(rem, 60_000)
    s = rem / 1000
    return f"{h:02d}:{m:02d}:{s:04.1f}"


class ExportService:
    def __init__(self, con: sqlite3.Connection, session: Session):
        self.con = con
        self.s = session

    def _src(self, media_id: int) -> Path:
        require_media_visible(self.con, self.s, media_id)
        p = resolve_media_path(self.con, media_id, reconnect=True)
        if p is None:
            raise FileNotFoundError("Fichier source introuvable (disque débranché ?).")
        return p

    def clip(self, media_id: int, start_ms: int, end_ms: int, dst: Path, precise: bool = False) -> Path:
        require(self.s, "export.clip")
        if end_ms <= start_ms:
            raise ValueError("Le point de sortie doit suivre le point d'entrée.")
        ffmpeg.export_clip(self._src(media_id), start_ms, end_ms, dst, precise)
        with Tx(self.con):
            audit(self.con, self.s, "export.clip", str(media_id), f"{fmt_tc(start_ms)}-{fmt_tc(end_ms)} -> {dst}")
        return dst

    def original(self, media_id: int, dst: Path) -> Path:
        require(self.s, "export.original")
        shutil.copy2(self._src(media_id), dst)
        with Tx(self.con):
            audit(self.con, self.s, "export.original", str(media_id), str(dst))
        return dst

    def reveal(self, media_id: int) -> Path:
        """Chemin du fichier original pour l'afficher dans son dossier (Explorateur / Finder).
        Même droit que la copie de l'original : l'accès au dossier permet de copier le fichier."""
        require(self.s, "export.original")
        src = self._src(media_id)
        with Tx(self.con):
            audit(self.con, self.s, "media.revealed", str(media_id), str(src))
        return src

    def subtitles(self, media_id: int, dst: Path) -> Path:
        require(self.s, "export.report")
        require_media_visible(self.con, self.s, media_id)
        segs = self.con.execute("SELECT start_ms, end_ms, text FROM transcript_segments WHERE media_id=? "
                                "ORDER BY start_ms", (media_id,)).fetchall()
        vtt = dst.suffix.lower() == ".vtt"
        lines = ["WEBVTT", ""] if vtt else []
        for i, s in enumerate(segs, 1):
            sep = "." if vtt else ","
            if not vtt:
                lines.append(str(i))
            lines += [f"{fmt_tc(s['start_ms'], sep)} --> {fmt_tc(s['end_ms'], sep)}", s["text"], ""]
        dst.write_text("\n".join(lines), encoding="utf-8")
        with Tx(self.con):
            audit(self.con, self.s, "export.subtitles", str(media_id), str(dst))
        return dst

    def results_csv(self, query: str, hits: list, dst: Path) -> Path:
        require(self.s, "export.report")
        with dst.open("w", newline="", encoding="utf-8-sig") as f:   # BOM : ouverture correcte dans Excel
            w = csv.writer(f, delimiter=";")
            w.writerow(["Requête", "Vidéo", "Fichier", "Début", "Fin", "Type", "Extrait", "Projet", "Date"])
            for h in hits:
                snippet = h.snippet.replace("<b>", "").replace("</b>", "")
                w.writerow([query, h.title, h.file_name, fmt_tc(h.start_ms, "."), fmt_tc(h.end_ms, "."),
                            h.kind, snippet, h.project or "", h.shot_date or ""])
        with Tx(self.con):
            audit(self.con, self.s, "export.report", None, f"{query!r} ({len(hits)} résultats) -> {dst}")
        return dst

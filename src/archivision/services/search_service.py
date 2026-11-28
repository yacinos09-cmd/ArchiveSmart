"""Recherche : parole (FTS5, BM25) + métadonnées, filtres, droits appliqués dans le SQL.

Syntaxe de la barre unifiée :
  mots libres            -> tous les mots dans un même passage de la transcription
  "phrase exacte"        -> phrase dite telle quelle
  -mot                   -> exclut les passages contenant ce mot
  projet:X  lieu:X  langue:fr  collection:X  tag:X  date:2015  date:2015..2018  date:2016-05
  dit: / voir:           -> réservés (phase 2 : « voir: » interrogera l'index visuel)
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field

from .auth_service import Session
from .authorization import require, require_media_visible, visible_media_sql

FILTER_KEYS = {"projet": "project", "lieu": "location", "langue": "language", "collection": "collection",
               "tag": "tag", "date": "date", "dit": "speech", "voir": "visual"}
_TOKEN = re.compile(r'(-?)(?:(\w+):)?(?:"([^"]*)"|(\S+))', re.UNICODE)
GROUP_GAP_MS = 15_000


class SearchError(Exception):
    pass


@dataclass
class ParsedQuery:
    words: list[str] = field(default_factory=list)
    phrases: list[str] = field(default_factory=list)
    excluded: list[str] = field(default_factory=list)
    filters: dict[str, str] = field(default_factory=dict)

    @property
    def has_text(self) -> bool:
        return bool(self.words or self.phrases)

    def fts(self) -> str:
        def q(s: str) -> str:
            return '"' + s.replace('"', '""') + '"'

        parts = [q(p) for p in self.phrases] + [q(w) for w in self.words]
        expr = " AND ".join(parts)
        for e in self.excluded:
            expr += f" NOT {q(e)}"
        return expr


def parse_query(text: str) -> ParsedQuery:
    pq = ParsedQuery()
    for neg, key, quoted, bare in _TOKEN.findall(text.strip()):
        value = quoted if quoted else bare
        if not key and bare.endswith(":") and bare[:-1].lower() in FILTER_KEYS:
            continue                   # « voir: » isolé, suivi d'un espace
        k = FILTER_KEYS.get(key.lower()) if key else None
        if key and k is None:          # « 10:30 » ou « http://... » : on garde le texte tel quel
            value = f"{key}:{value}"
        if k in ("speech", "visual"):
            # dit:/voir: préfixent le reste du texte ; en phase 1 tout est cherché dans la parole
            if value:
                (pq.phrases if quoted else pq.words).append(value)
            continue
        if k:
            if value:
                pq.filters[k] = value
            continue
        if not value:
            continue
        if neg:
            pq.excluded.append(value)
        elif quoted:
            pq.phrases.append(value)
        else:
            pq.words.extend(w for w in re.findall(r"\w+", value, re.UNICODE))
    return pq


@dataclass
class Hit:
    media_id: int
    title: str
    file_name: str
    start_ms: int
    end_ms: int
    snippet: str
    score: float
    kind: str                 # "parole" | "métadonnées"
    n_hits: int = 1
    thumb: str | None = None
    project: str | None = None
    shot_date: str | None = None


def _date_filter(value: str) -> tuple[str, list]:
    if ".." in value:
        lo, hi = value.split("..", 1)
    else:
        lo = hi = value
    lo = (lo or "0000").strip()
    hi = (hi or "9999").strip()
    # « 2018 » -> jusqu'à « 2018-12-31 » ; « 2016-05 » -> « 2016-05-31 » (comparaison de chaînes ISO)
    hi = hi + "-99-99"[len(hi) - 4:] if len(hi) < 10 else hi
    return "m.shot_date IS NOT NULL AND m.shot_date >= ? AND m.shot_date <= ?", [lo, hi]


def _filters_sql(pq: ParsedQuery) -> tuple[str, list]:
    clauses, args = [], []
    f = pq.filters
    if "project" in f:
        clauses.append("m.project LIKE ?")
        args.append(f"%{f['project']}%")
    if "location" in f:
        clauses.append("m.location LIKE ?")
        args.append(f"%{f['location']}%")
    if "language" in f:
        clauses.append("m.language = ?")
        args.append(f["language"].lower())
    if "collection" in f:
        clauses.append("m.collection_id IN (SELECT id FROM collections WHERE name LIKE ?)")
        args.append(f"%{f['collection']}%")
    if "tag" in f:
        clauses.append("m.id IN (SELECT mt.media_id FROM media_tags mt JOIN tags t ON t.id=mt.tag_id "
                       "WHERE t.name LIKE ?)")
        args.append(f"%{f['tag']}%")
    if "date" in f:
        c, a = _date_filter(f["date"])
        clauses.append(c)
        args += a
    return (" AND " + " AND ".join(clauses)) if clauses else "", args


class SearchService:
    def __init__(self, con: sqlite3.Connection, session: Session):
        self.con = con
        self.s = session

    def search(self, text: str, limit: int = 300) -> list[Hit]:
        require(self.s, "search.use")
        pq = parse_query(text)
        acl, acl_args = visible_media_sql(self.con, self.s, "m")
        fsql, fargs = _filters_sql(pq)
        thumb = "(SELECT path FROM thumbnails t WHERE t.media_id=m.id ORDER BY ABS(t.ts_ms - {ts}) LIMIT 1)"

        if not pq.has_text:
            if not pq.filters:
                return []
            rows = self.con.execute(
                f"""SELECT m.*, {thumb.format(ts='0')} AS thumb FROM media m
                    WHERE {acl}{fsql} ORDER BY m.shot_date DESC, m.id DESC LIMIT ?""",
                (*acl_args, *fargs, limit)).fetchall()
            return [Hit(r["id"], r["title"] or r["file_name"], r["file_name"], 0, 0, "", 0.0, "métadonnées",
                        0, r["thumb"], r["project"], r["shot_date"]) for r in rows]

        try:
            rows = self.con.execute(
                f"""SELECT s.media_id, s.start_ms, s.end_ms,
                           snippet(fts_transcript, 0, '<b>', '</b>', '…', 14) AS snip,
                           bm25(fts_transcript) AS bm25_score,
                           m.title, m.file_name, m.project, m.shot_date
                    FROM fts_transcript
                    JOIN transcript_segments s ON s.id = fts_transcript.rowid
                    JOIN media m ON m.id = s.media_id
                    WHERE fts_transcript MATCH ? AND {acl}{fsql}
                    ORDER BY bm25_score LIMIT 2000""",
                (pq.fts(), *acl_args, *fargs)).fetchall()
        except sqlite3.OperationalError as exc:
            raise SearchError(f"Requête invalide : {exc}") from None

        hits = self._group(rows)
        for h in hits[:limit]:   # vignette la plus proche du passage (calculée ici : portable entre versions SQLite)
            h.thumb = self._nearest_thumb(h.media_id, h.start_ms)

        # Correspondances dans les métadonnées (titre, projet, lieu, notes, nom de fichier, tags)
        terms = pq.phrases + pq.words
        meta_clause = " AND ".join(
            "(m.title LIKE ? OR m.file_name LIKE ? OR IFNULL(m.project,'') LIKE ? OR IFNULL(m.location,'') LIKE ?"
            " OR IFNULL(m.notes,'') LIKE ? OR m.id IN (SELECT mt.media_id FROM media_tags mt JOIN tags t"
            " ON t.id=mt.tag_id WHERE t.name LIKE ?))" for _ in terms)
        margs = [a for t in terms for a in [f"%{t}%"] * 6]
        seen = {h.media_id for h in hits}
        for r in self.con.execute(
                f"""SELECT m.*, {thumb.format(ts='0')} AS thumb FROM media m
                    WHERE {acl}{fsql} AND {meta_clause} LIMIT 200""", (*acl_args, *fargs, *margs)):
            if r["id"] not in seen:
                hits.append(Hit(r["id"], r["title"] or r["file_name"], r["file_name"], 0, 0,
                                "Correspondance dans les métadonnées", 0.0, "métadonnées", 1, r["thumb"],
                                r["project"], r["shot_date"]))
        return hits[:limit]

    @staticmethod
    def _group(rows: list[sqlite3.Row]) -> list[Hit]:
        """Fusionne les passages proches d'une même vidéo en un seul « moment »."""
        by_media: dict[int, list[sqlite3.Row]] = {}
        for r in rows:
            by_media.setdefault(r["media_id"], []).append(r)
        hits: list[Hit] = []
        for mid, rs in by_media.items():
            rs.sort(key=lambda r: r["start_ms"])
            cur: Hit | None = None
            for r in rs:
                score = -r["bm25_score"]  # bm25 : plus petit = meilleur
                if cur and r["start_ms"] - cur.end_ms <= GROUP_GAP_MS:
                    cur.end_ms = max(cur.end_ms, r["end_ms"])
                    cur.n_hits += 1
                    if score > cur.score:
                        cur.score, cur.snippet = score, r["snip"]
                    cur.score += 0.1  # léger bonus aux moments riches en occurrences
                    continue
                cur = Hit(mid, r["title"] or r["file_name"], r["file_name"], r["start_ms"], r["end_ms"],
                          r["snip"], score, "parole", 1, None, r["project"], r["shot_date"])
                hits.append(cur)
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits

    def _nearest_thumb(self, media_id: int, ts_ms: int) -> str | None:
        row = self.con.execute("SELECT path FROM thumbnails WHERE media_id=? ORDER BY ABS(ts_ms - ?) LIMIT 1",
                               (media_id, ts_ms)).fetchone()
        return row[0] if row else None

    def occurrences(self, media_id: int, text: str) -> list[tuple[int, int]]:
        """Plages [début, fin] d'une requête dans une vidéo : marqueurs de la timeline du lecteur."""
        require_media_visible(self.con, self.s, media_id)
        pq = parse_query(text)
        if not pq.has_text:
            return []
        try:
            return [(r[0], r[1]) for r in self.con.execute(
                """SELECT s.start_ms, s.end_ms FROM fts_transcript
                   JOIN transcript_segments s ON s.id=fts_transcript.rowid
                   WHERE fts_transcript MATCH ? AND s.media_id=? ORDER BY s.start_ms""", (pq.fts(), media_id))]
        except sqlite3.OperationalError:
            return []

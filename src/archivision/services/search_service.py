"""Recherche : parole (FTS5, BM25) + métadonnées, filtres, droits appliqués dans le SQL.

Syntaxe de la barre unifiée :
  mots libres            -> tous les mots dans un même passage de la transcription
  "phrase exacte"        -> phrase dite telle quelle
  -mot                   -> exclut les passages contenant ce mot
  projet:X  lieu:X  langue:fr  collection:X  tag:X  date:2015  date:2015..2018  date:2016-05
  dit: ...               -> uniquement dans la parole
  voir: ...              -> uniquement dans les images (analyse visuelle SigLIP 2)
  personne:"Nom"         -> apparitions d'une personnalité (visages) ; combinable avec des mots dits
Sans préfixe, parole et images sont cherchées ensemble et fusionnées (Reciprocal Rank Fusion).
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field

from .auth_service import Session
from .authorization import require, require_media_visible, visible_media_sql

FILTER_KEYS = {"projet": "project", "lieu": "location", "langue": "language", "collection": "collection",
               "tag": "tag", "date": "date", "personne": "person", "dit": "speech", "voir": "visual"}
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
    mode: str = "all"                     # all | speech (dit:) | visual (voir:)

    @property
    def has_text(self) -> bool:
        return bool(self.words or self.phrases)

    @property
    def free_text(self) -> str:
        """Texte de la requête pour l'encodeur d'images (phrases et mots, sans filtres)."""
        return " ".join(self.phrases + self.words)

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
            k0 = FILTER_KEYS[bare[:-1].lower()]
            if k0 in ("speech", "visual"):
                pq.mode = k0           # « voir: » isolé, suivi d'un espace
            continue
        k = FILTER_KEYS.get(key.lower()) if key else None
        if key and k is None:          # « 10:30 » ou « http://... » : on garde le texte tel quel
            value = f"{key}:{value}"
        if k in ("speech", "visual"):
            pq.mode = k                # dit:/voir: s'appliquent à toute la requête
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
    kind: str                 # "parole" | "image" | "parole + image" | "personne" | "métadonnées"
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
        self.notes: list[str] = []      # messages à afficher (modèle indisponible, personnalité inconnue…)

    def search(self, text: str, limit: int = 300) -> list[Hit]:
        require(self.s, "search.use")
        self.notes: list[str] = []
        pq = parse_query(text)
        acl, acl_args = visible_media_sql(self.con, self.s, "m")
        fsql, fargs = _filters_sql(pq)
        thumb = "(SELECT path FROM thumbnails t WHERE t.media_id=m.id ORDER BY ABS(t.ts_ms - {ts}) LIMIT 1)"

        if "person" in pq.filters:
            return self._person_hits(pq, acl, acl_args, fsql, fargs)[:limit]

        if not pq.has_text:
            if not pq.filters:
                return []
            rows = self.con.execute(
                f"""SELECT m.*, {thumb.format(ts='0')} AS thumb FROM media m
                    WHERE {acl}{fsql} ORDER BY m.shot_date DESC, m.id DESC LIMIT ?""",
                (*acl_args, *fargs, limit)).fetchall()
            return [Hit(r["id"], r["title"] or r["file_name"], r["file_name"], 0, 0, "", 0.0, "métadonnées",
                        0, r["thumb"], r["project"], r["shot_date"]) for r in rows]

        speech = [] if pq.mode == "visual" else self._speech_hits(pq, acl, acl_args, fsql, fargs)
        visual = [] if pq.mode == "speech" else self._visual_hits(pq, fsql, fargs)
        hits = _fuse(speech, visual)
        for h in hits[:limit]:   # vignette la plus proche du passage (calculée ici : portable entre versions SQLite)
            if h.thumb is None:
                h.thumb = self._nearest_thumb(h.media_id, h.start_ms)
        if pq.mode != "all":
            return hits[:limit]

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

    # ---------- Parole ----------
    def _speech_rows(self, pq: ParsedQuery, acl: str, acl_args: tuple, fsql: str, fargs: list,
                     media_id: int | None = None) -> list[sqlite3.Row]:
        extra = " AND s.media_id=?" if media_id is not None else ""
        try:
            return self.con.execute(
                f"""SELECT s.media_id, s.start_ms, s.end_ms,
                           snippet(fts_transcript, 0, '<b>', '</b>', '…', 14) AS snip,
                           bm25(fts_transcript) AS bm25_score,
                           m.title, m.file_name, m.project, m.shot_date
                    FROM fts_transcript
                    JOIN transcript_segments s ON s.id = fts_transcript.rowid
                    JOIN media m ON m.id = s.media_id
                    WHERE fts_transcript MATCH ? AND {acl}{fsql}{extra}
                    ORDER BY bm25_score LIMIT 2000""",
                (pq.fts(), *acl_args, *fargs, *([media_id] if media_id is not None else []))).fetchall()
        except sqlite3.OperationalError as exc:
            raise SearchError(f"Requête invalide : {exc}") from None

    def _speech_hits(self, pq, acl, acl_args, fsql, fargs) -> list[Hit]:
        return self._group(self._speech_rows(pq, acl, acl_args, fsql, fargs))

    # ---------- Images (SigLIP 2) ----------
    def _visual_moments(self, pq: ParsedQuery, fsql: str, fargs: list, media_id: int | None = None):
        from ..config import Settings
        from .visual_search import has_frame_vectors, query_embedder, visual_moments

        if not pq.has_text or not has_frame_vectors(self.con):
            if pq.mode == "visual" and not has_frame_vectors(self.con):
                self.notes.append("Aucune vidéo n'a encore d'analyse des images : cochez « Analyse visuelle » "
                                  "à l'import ou lancez-la depuis la Bibliothèque.")
            return []
        settings = Settings.load()
        try:
            qvec = query_embedder(settings.cpu_threads).text(pq.free_text)
        except Exception as exc:
            self.notes.append(f"Recherche dans les images indisponible : {exc}")
            return []
        return visual_moments(self.con, self.s, qvec, settings.visual_threshold, settings.frame_every_s * 1000,
                              fsql, tuple(fargs), media_id)

    def _visual_hits(self, pq, fsql, fargs) -> list[Hit]:
        meta = {}
        out = []
        for mo in self._visual_moments(pq, fsql, fargs):
            if mo.media_id not in meta:
                meta[mo.media_id] = self.con.execute(
                    "SELECT title, file_name, project, shot_date FROM media WHERE id=?", (mo.media_id,)).fetchone()
            r = meta[mo.media_id]
            out.append(Hit(mo.media_id, r["title"] or r["file_name"], r["file_name"], mo.start_ms, mo.end_ms,
                           f"Correspondance visuelle « {pq.free_text} » (score {mo.score:.3f})", mo.score, "image",
                           mo.n, self._nearest_thumb(mo.media_id, mo.best_ts), r["project"], r["shot_date"]))
        return out

    # ---------- Personnalités (visages) ----------
    def _person_moments(self, pq: ParsedQuery, fsql: str, fargs: list, media_id: int | None = None):
        from ..config import Settings
        from .person_service import PersonService
        from .visual_search import face_moments

        if not self.s.can("faces.search"):
            self.notes.append("Votre rôle ne permet pas la recherche de personnalités.")
            return [], []
        ps = PersonService(self.con, self.s)
        ids = ps.find_ids(pq.filters["person"])
        if not ids:
            self.notes.append(f"Aucune personnalité ne correspond à « {pq.filters['person']} » "
                              "(onglet Personnalités).")
            return [], []
        names = [r[0] for r in self.con.execute(
            f"SELECT name FROM persons WHERE id IN ({','.join('?' * len(ids))})", ids)]
        settings = Settings.load()
        moments = face_moments(self.con, self.s, ps.reference_vectors(ids), settings.face_threshold,
                               settings.frame_every_s * 1000, fsql, tuple(fargs), media_id)
        return moments, names

    def _person_hits(self, pq, acl, acl_args, fsql, fargs) -> list[Hit]:
        moments, names = self._person_moments(pq, fsql, fargs)
        if pq.has_text and moments:
            # « personne:X budget » : apparitions de X à moins de 30 s d'un passage où « budget » est dit
            near = {}
            for r in self._speech_rows(pq, acl, acl_args, fsql, fargs):
                near.setdefault(r["media_id"], []).append((r["start_ms"], r["end_ms"]))
            moments = [m for m in moments if any(a - 30_000 <= m.end_ms and m.start_ms <= b + 30_000
                                                 for a, b in near.get(m.media_id, []))]
        out = []
        for mo in moments:
            r = self.con.execute("SELECT title, file_name, project, shot_date FROM media WHERE id=?",
                                 (mo.media_id,)).fetchone()
            out.append(Hit(mo.media_id, r["title"] or r["file_name"], r["file_name"], mo.start_ms, mo.end_ms,
                           f"{' / '.join(names)} — ressemblance {mo.score:.2f}", mo.score, "personne", mo.n,
                           self._nearest_thumb(mo.media_id, mo.best_ts), r["project"], r["shot_date"]))
        return out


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
        """Plages [début, fin] d'une requête dans une vidéo : marqueurs de la timeline du lecteur
        (passages dits, moments visuels et apparitions de personnalités)."""
        require_media_visible(self.con, self.s, media_id)
        self.notes = []
        pq = parse_query(text)
        out: list[tuple[int, int]] = []
        try:
            if "person" in pq.filters:
                moments, _ = self._person_moments(pq, "", [], media_id)
                out += [(m.start_ms, m.end_ms) for m in moments]
            elif pq.has_text:
                acl, acl_args = visible_media_sql(self.con, self.s, "m")
                if pq.mode != "visual":
                    out += [(r["start_ms"], r["end_ms"]) for r in self._speech_rows(pq, acl, acl_args, "", [],
                                                                                    media_id)]
                if pq.mode != "speech":
                    out += [(m.start_ms, m.end_ms) for m in self._visual_moments(pq, "", [], media_id)]
        except SearchError:
            return []
        return sorted(set(out))


def _fuse(speech: list[Hit], visual: list[Hit], k: int = 60) -> list[Hit]:
    """Reciprocal Rank Fusion : chaque liste est classée séparément (scores non comparables), puis un moment
    trouvé à la fois dans la parole et dans l'image (même vidéo, à moins de 10 s) cumule les deux rangs."""
    rrf: dict[int, float] = {}
    for i, h in enumerate(speech):
        rrf[id(h)] = 1.0 / (k + i + 1)
    merged = list(speech)
    for i, v in enumerate(visual):
        score = 0.8 / (k + i + 1)
        twin = next((h for h in speech if h.media_id == v.media_id and v.start_ms - 10_000 <= h.end_ms
                     and h.start_ms <= v.end_ms + 10_000), None)
        if twin is not None:
            rrf[id(twin)] += score
            if twin.kind == "parole":
                twin.kind = "parole + image"
            continue
        rrf[id(v)] = score
        merged.append(v)
    merged.sort(key=lambda h: rrf[id(h)], reverse=True)
    return merged

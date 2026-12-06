"""Recherche : parole (FTS5, BM25) + métadonnées, filtres, droits appliqués dans le SQL.

Syntaxe de la barre unifiée :
  mots libres            -> tous les mots dans un même passage de la transcription
  "phrase exacte"        -> phrase dite telle quelle
  -mot                   -> exclut les passages contenant ce mot
  projet:X  lieu:X  langue:fr  collection:X  tag:X  date:2015  date:2015..2018  date:2016-05
  dit: ...               -> uniquement dans la parole
  voir: ...              -> uniquement dans les images (analyse visuelle SigLIP 2)
  texte: ...             -> uniquement dans le texte affiché à l'écran (bandeaux, titres, panneaux)
  personne:"Nom"         -> apparitions d'une personnalité (visage et voix) ; combinable avec des mots dits
Sans préfixe, parole, texte à l'écran et images sont cherchés ensemble et fusionnés (Reciprocal Rank Fusion).
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field

from .auth_service import Session
from .authorization import require, require_media_visible, visible_media_sql

FILTER_KEYS = {"projet": "project", "lieu": "location", "langue": "language", "collection": "collection",
               "tag": "tag", "date": "date", "personne": "person", "dit": "speech", "voir": "visual",
               "texte": "screen", "ecran": "screen", "écran": "screen"}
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
    mode: str = "all"                     # all | speech (dit:) | visual (voir:) | screen (texte:)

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
            if k0 in ("speech", "visual", "screen"):
                pq.mode = k0           # « voir: » isolé, suivi d'un espace
            continue
        k = FILTER_KEYS.get(key.lower()) if key else None
        if key and k is None:          # « 10:30 » ou « http://... » : on garde le texte tel quel
            value = f"{key}:{value}"
        if k in ("speech", "visual", "screen"):
            pq.mode = k                # dit:/voir:/texte: s'appliquent à toute la requête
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
    kind: str                 # "parole" | "texte à l'écran" | "image" | combinaisons « + » | "personne" | "métadonnées"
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
    if "collection_id" in f:
        clauses.append("m.collection_id = ?")
        args.append(int(f["collection_id"]))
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

    def facets(self) -> tuple[list[int], list[tuple[int, str]]]:
        """Années de tournage et collections présentes parmi les vidéos visibles (menus de la barre de recherche)."""
        require(self.s, "search.use")
        acl, acl_args = visible_media_sql(self.con, self.s, "m")
        years = [int(r[0]) for r in self.con.execute(
            f"""SELECT DISTINCT substr(m.shot_date, 1, 4) AS y FROM media m
                WHERE {acl} AND m.shot_date GLOB '[0-9][0-9][0-9][0-9]*' ORDER BY y DESC""", acl_args)]
        colls = [(r[0], r[1]) for r in self.con.execute(
            f"""SELECT DISTINCT c.id, c.name FROM collections c JOIN media m ON m.collection_id = c.id
                WHERE {acl} ORDER BY c.name COLLATE NOCASE""", acl_args)]
        return years, colls

    def search(self, text: str, limit: int = 300, year: int | None = None,
               collection_id: int | None = None) -> list[Hit]:
        """year / collection_id : choix des menus déroulants de la barre de recherche (prioritaires sur
        date: et collection: tapés dans la requête)."""
        require(self.s, "search.use")
        self.notes: list[str] = []
        pq = parse_query(text)
        if year:
            pq.filters["date"] = str(int(year))
        if collection_id is not None:
            pq.filters.pop("collection", None)
            pq.filters["collection_id"] = str(int(collection_id))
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

        speech = self._speech_hits(pq, acl, acl_args, fsql, fargs) if pq.mode in ("all", "speech") else []
        screen = self._screen_hits(pq, acl, acl_args, fsql, fargs) if pq.mode in ("all", "screen") else []
        visual = self._visual_hits(pq, fsql, fargs) if pq.mode in ("all", "visual") else []
        hits = _fuse([(speech, 1.0), (screen, 0.9), (visual, 0.8)])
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

    # ---------- Texte à l'écran (OCR) ----------
    @staticmethod
    def _screen_query(pq: ParsedQuery) -> tuple[str, list[str]]:
        """Requête trigrammes sur le texte normalisé : chaque terme est cherché comme sous-chaîne
        (« ministre » trouve « ministredelasante »). Les termes de moins de 3 lettres passent par LIKE."""
        from ..ai.ocr import normalize

        terms = [normalize(t) for t in pq.phrases + pq.words]
        terms = [t for t in terms if t]
        long = [t for t in terms if len(t) >= 3]
        expr = " AND ".join('"' + t.replace('"', '""') + '"' for t in long)
        for e in (normalize(x) for x in pq.excluded):
            if len(e) >= 3 and expr:
                expr += ' NOT "' + e.replace('"', '""') + '"'
        return expr, [t for t in terms if len(t) < 3]

    def _screen_rows(self, pq, acl, acl_args, fsql, fargs, media_id: int | None = None) -> list[sqlite3.Row]:
        expr, short = self._screen_query(pq)
        if not expr and not short:
            return []
        extra = " AND st.media_id=?" if media_id is not None else ""
        like = "".join(" AND st.norm LIKE ?" for _ in short)
        if expr:
            sql = f"""SELECT st.media_id, st.start_ms, st.end_ms, st.text AS snip, bm25(fts_screen) AS bm25_score,
                             m.title, m.file_name, m.project, m.shot_date
                      FROM fts_screen JOIN screen_text st ON st.id = fts_screen.rowid JOIN media m ON m.id = st.media_id
                      WHERE fts_screen MATCH ? AND {acl}{fsql}{like}{extra} ORDER BY bm25_score LIMIT 2000"""
            args = (expr, *acl_args, *fargs)
        else:
            sql = f"""SELECT st.media_id, st.start_ms, st.end_ms, st.text AS snip, -1.0 AS bm25_score,
                             m.title, m.file_name, m.project, m.shot_date
                      FROM screen_text st JOIN media m ON m.id = st.media_id
                      WHERE {acl}{fsql}{like}{extra} LIMIT 2000"""
            args = (*acl_args, *fargs)
        try:
            return self.con.execute(sql, (*args, *[f"%{s}%" for s in short],
                                          *([media_id] if media_id is not None else []))).fetchall()
        except sqlite3.OperationalError as exc:
            raise SearchError(f"Requête invalide : {exc}") from None

    def _screen_hits(self, pq, acl, acl_args, fsql, fargs) -> list[Hit]:
        hits = self._group(self._screen_rows(pq, acl, acl_args, fsql, fargs))
        for h in hits:
            h.kind = "texte à l'écran"
            h.snippet = "« " + h.snippet + " »"
        return hits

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
        from .visual_search import voice_moments

        ps = PersonService(self.con, self.s)
        ids = ps.find_ids(pq.filters["person"])
        if not ids:
            self.notes.append(f"Aucune personnalité ne correspond à « {pq.filters['person']} » "
                              "(onglet Personnalités).")
            return [], []
        names = [r[0] for r in self.con.execute(
            f"SELECT name FROM persons WHERE id IN ({','.join('?' * len(ids))})", ids)]
        settings = Settings.load()
        moments = [(m, "visage") for m in face_moments(self.con, self.s, ps.reference_vectors(ids),
                                                       settings.face_threshold, settings.frame_every_s * 1000,
                                                       fsql, tuple(fargs), media_id)]
        moments += [(m, "voix") for m in voice_moments(self.con, self.s, ps.voice_vectors(ids),
                                                       settings.voice_threshold, fsql, tuple(fargs), media_id)]
        return moments, names

    def _person_hits(self, pq, acl, acl_args, fsql, fargs) -> list[Hit]:
        moments, names = self._person_moments(pq, fsql, fargs)
        if pq.has_text and moments:
            # « personne:X budget » : apparitions de X à moins de 30 s d'un passage où « budget » est dit
            near = {}
            for r in self._speech_rows(pq, acl, acl_args, fsql, fargs):
                near.setdefault(r["media_id"], []).append((r["start_ms"], r["end_ms"]))
            moments = [(m, s) for m, s in moments if any(a - 30_000 <= m.end_ms and m.start_ms <= b + 30_000
                                                         for a, b in near.get(m.media_id, []))]
        out = []
        for mo, src in moments:
            r = self.con.execute("SELECT title, file_name, project, shot_date FROM media WHERE id=?",
                                 (mo.media_id,)).fetchone()
            out.append(Hit(mo.media_id, r["title"] or r["file_name"], r["file_name"], mo.start_ms, mo.end_ms,
                           f"{' / '.join(names)} — {src}, ressemblance {mo.score:.2f}", mo.score, "personne", mo.n,
                           self._nearest_thumb(mo.media_id, mo.best_ts), r["project"], r["shot_date"]))
        out.sort(key=lambda h: h.score, reverse=True)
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
                out += [(m.start_ms, m.end_ms) for m, _src in moments]
            elif pq.has_text:
                acl, acl_args = visible_media_sql(self.con, self.s, "m")
                if pq.mode in ("all", "speech"):
                    out += [(r["start_ms"], r["end_ms"]) for r in self._speech_rows(pq, acl, acl_args, "", [],
                                                                                    media_id)]
                if pq.mode in ("all", "screen"):
                    out += [(r["start_ms"], r["end_ms"]) for r in self._screen_rows(pq, acl, acl_args, "", [],
                                                                                    media_id)]
                if pq.mode in ("all", "visual"):
                    out += [(m.start_ms, m.end_ms) for m in self._visual_moments(pq, "", [], media_id)]
        except SearchError:
            return []
        return sorted(set(out))


def _fuse(lists: list[tuple[list[Hit], float]], k: int = 60) -> list[Hit]:
    """Reciprocal Rank Fusion : chaque liste (parole, texte à l'écran, images) est classée séparément (scores non
    comparables), pondérée, puis un même moment trouvé par plusieurs moyens (même vidéo, à moins de 10 s)
    cumule ses rangs et devient par exemple « parole + texte à l'écran »."""
    rrf: dict[int, float] = {}
    merged: list[Hit] = []
    for hits, weight in lists:
        for i, h in enumerate(hits):
            score = weight / (k + i + 1)
            twin = next((m for m in merged if m.media_id == h.media_id and h.start_ms - 10_000 <= m.end_ms
                         and m.start_ms <= h.end_ms + 10_000 and h.kind not in m.kind), None)
            if twin is not None:
                rrf[id(twin)] += score
                twin.kind = f"{twin.kind} + {h.kind}"
                continue
            rrf[id(h)] = score
            merged.append(h)
    merged.sort(key=lambda h: rrf[id(h)], reverse=True)
    return merged

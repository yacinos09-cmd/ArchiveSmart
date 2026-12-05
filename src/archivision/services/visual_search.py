"""Recherche dans les vecteurs d'images (SigLIP 2) et de visages (SFace), droits appliqués.

Les vecteurs sont chargés une fois en mémoire (matrice numpy) et rechargés seulement si la table a changé :
une recherche sur 1 million d'images prend quelques dizaines de millisecondes.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass

import numpy as np

from .auth_service import Session
from .authorization import visible_media_sql

_CACHE: dict = {}
_LOCK = threading.Lock()


def _db_key(con: sqlite3.Connection) -> str:
    row = con.execute("PRAGMA database_list").fetchone()
    return row[2] or f"mem:{id(con)}"


def _matrix(con: sqlite3.Connection, table: str, dim_dtype) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """(ids, media_ids, ts_ms, vecteurs float32) de `table`, mis en cache."""
    sig = con.execute(f"SELECT COUNT(*), IFNULL(MAX(id), 0) FROM {table}").fetchone()
    key = (_db_key(con), table)
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and hit[0] == tuple(sig):
            return hit[1]
        rows = con.execute(f"SELECT id, media_id, ts_ms, vec FROM {table} ORDER BY id").fetchall()
        if rows:
            ids = np.fromiter((r[0] for r in rows), np.int64, len(rows))
            mids = np.fromiter((r[1] for r in rows), np.int64, len(rows))
            ts = np.fromiter((r[2] for r in rows), np.int64, len(rows))
            vecs = np.stack([np.frombuffer(r[3], dim_dtype) for r in rows]).astype(np.float32)
        else:
            ids = mids = ts = np.zeros(0, np.int64)
            vecs = np.zeros((0, 1), np.float32)
        data = (ids, mids, ts, vecs)
        _CACHE[key] = (tuple(sig), data)
        return data


def has_frame_vectors(con: sqlite3.Connection) -> bool:
    return con.execute("SELECT 1 FROM frame_vectors LIMIT 1").fetchone() is not None


@dataclass
class Moment:
    media_id: int
    start_ms: int
    end_ms: int
    score: float
    n: int
    best_ts: int
    best_id: int


def group_moments(media_ids, ts, scores, ids, gap_ms: int, span_ms: int) -> list[Moment]:
    """Regroupe les correspondances proches d'une même vidéo en « moments » [début, fin]."""
    order = np.lexsort((ts, media_ids))
    out: list[Moment] = []
    cur: Moment | None = None
    for k in order:
        mid, t, s, i = int(media_ids[k]), int(ts[k]), float(scores[k]), int(ids[k])
        if cur and cur.media_id == mid and t - cur.end_ms <= gap_ms:
            cur.end_ms = max(cur.end_ms, t + span_ms)
            cur.n += 1
            if s > cur.score:
                cur.score, cur.best_ts, cur.best_id = s, t, i
            continue
        cur = Moment(mid, t, t + span_ms, s, 1, t, i)
        out.append(cur)
    out.sort(key=lambda m: m.score, reverse=True)
    return out


def _visible(con: sqlite3.Connection, session: Session, media_ids, filters_sql: str = "",
             filters_args: tuple = ()) -> set[int]:
    if len(media_ids) == 0:
        return set()
    acl, acl_args = visible_media_sql(con, session, "m")
    rows = con.execute(f"SELECT m.id FROM media m WHERE m.id IN (SELECT value FROM json_each(?)) AND {acl}"
                       f"{filters_sql}", (json.dumps(sorted({int(x) for x in media_ids})), *acl_args,
                                          *filters_args)).fetchall()
    return {r[0] for r in rows}


def visual_moments(con: sqlite3.Connection, session: Session, qvec: np.ndarray, threshold: float,
                   every_ms: int, filters_sql: str = "", filters_args: tuple = (), media_id: int | None = None,
                   top: int = 600) -> list[Moment]:
    ids, mids, ts, vecs = _matrix(con, "frame_vectors", np.float16)
    if len(ids) == 0 or vecs.shape[1] != qvec.shape[0]:
        return []
    sims = vecs @ qvec.astype(np.float32)
    mask = sims >= threshold
    if media_id is not None:
        mask &= mids == media_id
    idx = np.nonzero(mask)[0]
    if len(idx) > top:
        idx = idx[np.argsort(-sims[idx])[:top]]
    allowed = _visible(con, session, mids[idx], filters_sql, filters_args)
    idx = np.array([i for i in idx if int(mids[i]) in allowed], dtype=np.int64)
    if len(idx) == 0:
        return []
    return group_moments(mids[idx], ts[idx], sims[idx], ids[idx], gap_ms=every_ms * 3, span_ms=every_ms)


def face_moments(con: sqlite3.Connection, session: Session, refs: np.ndarray, threshold: float,
                 every_ms: int, filters_sql: str = "", filters_args: tuple = (),
                 media_id: int | None = None) -> list[Moment]:
    """Moments où apparaît un visage proche d'au moins une photo de référence (cosinus SFace ≥ seuil)."""
    ids, mids, ts, vecs = _matrix(con, "faces", np.float32)
    if len(ids) == 0 or len(refs) == 0:
        return []
    sims = (vecs @ refs.astype(np.float32).T).max(axis=1)
    mask = sims >= threshold
    if media_id is not None:
        mask &= mids == media_id
    idx = np.nonzero(mask)[0]
    allowed = _visible(con, session, mids[idx], filters_sql, filters_args)
    idx = np.array([i for i in idx if int(mids[i]) in allowed], dtype=np.int64)
    if len(idx) == 0:
        return []
    return group_moments(mids[idx], ts[idx], sims[idx], ids[idx], gap_ms=every_ms * 3, span_ms=every_ms)


def _voice_matrix(con: sqlite3.Connection):
    """(segment_ids, media_ids, début, fin, intervenant, vecteurs) des passages ayant une signature vocale."""
    sig = con.execute("SELECT COUNT(*), IFNULL(MAX(segment_id), 0), IFNULL(SUM(speaker), 0) "
                      "FROM segment_voices").fetchone()
    key = (_db_key(con), "segment_voices")
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and hit[0] == tuple(sig):
            return hit[1]
        rows = con.execute("""SELECT sv.segment_id, sv.media_id, s.start_ms, s.end_ms, IFNULL(sv.speaker, 0), sv.vec
                              FROM segment_voices sv JOIN transcript_segments s ON s.id = sv.segment_id
                              ORDER BY sv.segment_id""").fetchall()
        if rows:
            cols = [np.fromiter((r[k] for r in rows), np.int64, len(rows)) for k in range(5)]
            vecs = np.stack([np.frombuffer(r[5], np.float16) for r in rows]).astype(np.float32)
        else:
            cols = [np.zeros(0, np.int64)] * 5
            vecs = np.zeros((0, 1), np.float32)
        data = (*cols, vecs)
        _CACHE[key] = (tuple(sig), data)
        return data


def voice_moments(con: sqlite3.Connection, session: Session, refs: np.ndarray, threshold: float,
                  filters_sql: str = "", filters_args: tuple = (), media_id: int | None = None) -> list[Moment]:
    """Passages dont la voix ressemble à au moins un échantillon de référence (similarité CAM++ ≥ seuil).
    Les passages voisins d'une même vidéo sont regroupés (écart ≤ 5 s)."""
    ids, mids, starts, ends, _spk, vecs = _voice_matrix(con)
    if len(ids) == 0 or len(refs) == 0 or vecs.shape[1] != refs.shape[1]:
        return []
    sims = (vecs @ refs.astype(np.float32).T).max(axis=1)
    mask = sims >= threshold
    if media_id is not None:
        mask &= mids == media_id
    idx = np.nonzero(mask)[0]
    allowed = _visible(con, session, mids[idx], filters_sql, filters_args)
    idx = np.array([i for i in idx if int(mids[i]) in allowed], dtype=np.int64)
    out: list[Moment] = []
    cur: Moment | None = None
    for k in sorted(idx, key=lambda i: (int(mids[i]), int(starts[i]))):
        mid, a, b, s = int(mids[k]), int(starts[k]), int(ends[k]), float(sims[k])
        if cur and cur.media_id == mid and a - cur.end_ms <= 5000:
            cur.end_ms = max(cur.end_ms, b)
            cur.n += 1
            if s > cur.score:
                cur.score, cur.best_ts, cur.best_id = s, a, int(ids[k])
            continue
        cur = Moment(mid, a, b, s, 1, a, int(ids[k]))
        out.append(cur)
    out.sort(key=lambda m: m.score, reverse=True)
    return out


def speaker_profiles(con: sqlite3.Connection, media_id: int) -> dict[int, np.ndarray]:
    """Signature moyenne de chaque intervenant d'une vidéo (pour reconnaître une personnalité connue)."""
    from ..ai.vision import l2norm

    groups: dict[int, list[np.ndarray]] = {}
    for spk, vec in con.execute("SELECT speaker, vec FROM segment_voices WHERE media_id=? AND speaker IS NOT NULL",
                                (media_id,)):
        groups.setdefault(spk, []).append(np.frombuffer(vec, np.float16).astype(np.float32))
    return {k: l2norm(np.mean(v, axis=0)) for k, v in groups.items()}


# Modèles partagés dans le processus de l'interface (chargés à la première recherche)
_MODELS: dict = {}


def query_embedder(threads: int = 4):
    with _LOCK:
        if "embedder" not in _MODELS:
            from ..ai.vision import make_embedder

            _MODELS["embedder"] = make_embedder(threads)
        return _MODELS["embedder"]


def face_analyzer():
    with _LOCK:
        if "faces" not in _MODELS:
            from ..ai.vision import FaceAnalyzer

            _MODELS["faces"] = FaceAnalyzer()
        return _MODELS["faces"]


def voice_embedder():
    with _LOCK:
        if "voice" not in _MODELS:
            from ..ai.voice import make_voice_embedder

            _MODELS["voice"] = make_voice_embedder()
        return _MODELS["voice"]

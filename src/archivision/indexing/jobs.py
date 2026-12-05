"""File d'indexation persistante (table `jobs`)."""
from __future__ import annotations

import sqlite3

from ..infra.db import Tx

# (étape, ordre pour une même vidéo, priorité de base). Les étapes rapides passent d'abord
# sur toute la bibliothèque : on peut parcourir une archive importée avant la fin de l'IA.
PIPELINE: list[tuple[str, int, int]] = [
    ("probe", 1, 10),
    ("thumbs", 2, 20),
    ("transcribe", 3, 50),
    ("visual", 4, 70),          # phase 2/3 : scènes, visages, texte à l'écran (si coché)
    ("voices", 5, 60),          # phase 3 : intervenants et voix (si coché, après la transcription)
    ("finalize", 9, 80),
]
MAX_ATTEMPTS = 3
STEP_LABELS = {"probe": "Analyse du fichier", "thumbs": "Vignettes", "transcribe": "Transcription",
               "visual": "Analyse des images", "voices": "Intervenants (voix)", "finalize": "Finalisation"}


def enqueue_pipeline(con: sqlite3.Connection, media_id: int, reset: bool = False) -> None:
    """À appeler dans une transaction."""
    if reset:
        con.execute("DELETE FROM jobs WHERE media_id=?", (media_id,))
        con.execute("UPDATE media SET status='new' WHERE id=?", (media_id,))
    row = con.execute("SELECT analyze_scenes, analyze_faces, analyze_ocr, analyze_voices FROM media WHERE id=?",
                      (media_id,)).fetchone()
    visual = bool(row and (row[0] or row[1] or row[2]))
    voices = bool(row and row[3])
    for step, seq, prio in PIPELINE:
        if (step == "visual" and not visual) or (step == "voices" and not voices):
            continue
        con.execute("INSERT OR IGNORE INTO jobs(media_id, step, seq, priority) VALUES (?,?,?,?)",
                    (media_id, step, seq, prio))


def enqueue_steps(con: sqlite3.Connection, media_id: int, steps: list[str]) -> None:
    """Analyses demandées après coup (vidéo déjà indexée) : (re)met les étapes en file, puis la finalisation.
    À appeler dans une transaction, après avoir positionné les options analyze_* de la vidéo."""
    steps = [s for s in steps if s != "finalize"] + ["finalize"]
    con.execute(f"DELETE FROM jobs WHERE media_id=? AND step IN ({','.join('?' * len(steps))})", (media_id, *steps))
    for step in steps:
        _, seq, prio = next(p for p in PIPELINE if p[0] == step)
        # étape précédente non faite (transcription en attente) : l'ordre `seq` est respecté par claim_next
        con.execute("INSERT INTO jobs(media_id, step, seq, priority) VALUES (?,?,?,?)", (media_id, step, seq, prio))


def enqueue_visual(con: sqlite3.Connection, media_id: int) -> None:
    enqueue_steps(con, media_id, ["visual"])


def recover_interrupted(con: sqlite3.Connection) -> int:
    """Au démarrage : les tâches 'running' d'une session interrompue repartent en file."""
    with Tx(con):
        return con.execute("UPDATE jobs SET status='queued', progress=0 WHERE status='running'").rowcount


def claim_next(con: sqlite3.Connection) -> sqlite3.Row | None:
    """Prend la prochaine tâche dont les étapes précédentes de la même vidéo sont terminées."""
    with Tx(con):
        row = con.execute(
            """SELECT j.* FROM jobs j
               WHERE j.status='queued'
                 AND NOT EXISTS (SELECT 1 FROM jobs p WHERE p.media_id=j.media_id AND p.seq<j.seq
                                 AND p.status<>'done')
               ORDER BY j.priority, j.id LIMIT 1""").fetchone()
        if row is None:
            return None
        con.execute("UPDATE jobs SET status='running', started_at=datetime('now'), attempts=attempts+1, "
                    "progress=0, error=NULL WHERE id=?", (row["id"],))
        con.execute("UPDATE media SET status='indexing' WHERE id=? AND status IN ('new','error')",
                    (row["media_id"],))
    return con.execute("SELECT * FROM jobs WHERE id=?", (row["id"],)).fetchone()


def set_progress(con: sqlite3.Connection, job_id: int, progress: float) -> None:
    con.execute("UPDATE jobs SET progress=? WHERE id=?", (max(0.0, min(1.0, progress)), job_id))


def complete(con: sqlite3.Connection, job_id: int) -> None:
    with Tx(con):
        con.execute("UPDATE jobs SET status='done', progress=1, finished_at=datetime('now') WHERE id=?", (job_id,))


def fail(con: sqlite3.Connection, job_id: int, error: str) -> bool:
    """Renvoie True si la tâche sera retentée."""
    with Tx(con):
        row = con.execute("SELECT attempts, media_id FROM jobs WHERE id=?", (job_id,)).fetchone()
        retry = row["attempts"] < MAX_ATTEMPTS
        con.execute("UPDATE jobs SET status=?, error=?, finished_at=datetime('now') WHERE id=?",
                    ("queued" if retry else "error", error[:2000], job_id))
        if not retry:
            con.execute("UPDATE media SET status='error' WHERE id=? AND status<>'missing'", (row["media_id"],))
    return retry


def retry_errors(con: sqlite3.Connection, media_id: int | None = None) -> int:
    with Tx(con):
        sql = "UPDATE jobs SET status='queued', attempts=0, error=NULL WHERE status='error'"
        return con.execute(sql + (" AND media_id=?" if media_id else ""),
                           (media_id,) if media_id else ()).rowcount


def set_priority(con: sqlite3.Connection, media_id: int, urgent: bool) -> None:
    """Passe toutes les étapes d'une vidéo devant (urgent) ou les remet à leur priorité normale."""
    with Tx(con):
        for step, _seq, prio in PIPELINE:
            con.execute("UPDATE jobs SET priority=? WHERE media_id=? AND step=?",
                        (prio - 1000 if urgent else prio, media_id, step))


def is_paused(con: sqlite3.Connection) -> bool:
    row = con.execute("SELECT value FROM kv WHERE key='indexer.paused'").fetchone()
    return bool(row and row[0] == "1")


def set_paused(con: sqlite3.Connection, paused: bool) -> None:
    con.execute("INSERT OR REPLACE INTO kv(key, value) VALUES ('indexer.paused', ?)", ("1" if paused else "0",))


def set_status(con: sqlite3.Connection, text: str) -> None:
    """Message affiché dans l'onglet Indexation et la barre d'état (ex. téléchargement du modèle)."""
    con.execute("INSERT OR REPLACE INTO kv(key, value) VALUES ('indexer.status', ?)", (text,))


def get_status(con: sqlite3.Connection) -> str:
    row = con.execute("SELECT value FROM kv WHERE key='indexer.status'").fetchone()
    return row[0] if row and row[0] else ""


# Étape « courante » d'une vidéo : la première qui n'est pas terminée (les suivantes l'attendent).
_CURRENT_STEP = """j.status IN ('queued','running','error')
           AND NOT EXISTS (SELECT 1 FROM jobs p WHERE p.media_id=j.media_id AND p.seq<j.seq AND p.status<>'done')"""


def overview(con: sqlite3.Connection) -> list[sqlite3.Row]:
    """Une ligne par vidéo non terminée, sur son étape en cours."""
    return con.execute(
        f"""SELECT j.*, m.file_name, m.title, m.duration_ms FROM jobs j JOIN media m ON m.id=j.media_id
           WHERE {_CURRENT_STEP}
           ORDER BY CASE j.status WHEN 'running' THEN 0 WHEN 'error' THEN 2 ELSE 1 END, j.priority, j.id
           LIMIT 2000""").fetchall()


def video_counts(con: sqlite3.Connection) -> dict[str, int]:
    """Nombre de vidéos par état de leur étape en cours : queued, running, error."""
    return {r[0]: r[1] for r in con.execute(
        f"SELECT j.status, COUNT(*) FROM jobs j WHERE {_CURRENT_STEP} GROUP BY j.status")}


def counts(con: sqlite3.Connection) -> dict[str, int]:
    return {r[0]: r[1] for r in con.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status")}

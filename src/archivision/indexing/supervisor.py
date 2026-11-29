"""Processus d'indexation séparé de l'interface.

L'interface le démarre avec `IndexerProcess.start()` ; il dépile la table `jobs`, respecte la pause
(clé kv `indexer.paused`), tourne en priorité basse et se met en pause sur batterie si demandé.
Un plantage d'un modèle n'affecte jamais l'interface.
"""
from __future__ import annotations

import logging
import multiprocessing as mp
import os
import sys
import time
import traceback
from pathlib import Path

import psutil

from ..config import Settings, data_root, ensure_std_streams
from ..infra.db import connect
from . import jobs as jobq
from .steps import STEPS, Context, StepError, throttled

log = logging.getLogger("archivision.indexer")


def _lower_priority() -> None:
    try:
        p = psutil.Process()
        if sys.platform == "win32":
            p.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
        else:
            p.nice(10)
    except Exception:
        pass


def _on_battery() -> bool:
    try:
        b = psutil.sensors_battery()
        return bool(b and not b.power_plugged)
    except Exception:
        return False


def _limit_threads(n: int) -> None:
    for var in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ[var] = str(n)


def run_indexer(db_file: str, stop_event, idle_sleep: float = 2.0, once: bool = False) -> None:
    """Boucle principale. `once=True` : traite la file puis s'arrête (tests, ligne de commande)."""
    ensure_std_streams()                                   # processus fils de l'exécutable fenêtré
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    logging.basicConfig(filename=str(data_root() / "logs" / "indexer.log"), level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    settings = Settings.load()
    _limit_threads(settings.cpu_threads)
    if settings.low_priority:
        _lower_priority()
    from ..ai.hardware import gpu_blocker, register_cuda_dlls, resolve_profile

    register_cuda_dlls()
    profile = resolve_profile(settings.hardware_profile)
    blocker = gpu_blocker() if profile == "cpu" and settings.hardware_profile != "cpu" else None
    log.info("Indexeur démarré (profil %s, pid %s)", profile, os.getpid())
    con = connect(db_file)
    jobq.recover_interrupted(con)
    ctx = Context(settings, profile, con)
    jobq.set_status(con, f"Indexeur démarré (profil {profile})"
                    + (f" — {blocker} En attendant, la transcription utilise le processeur." if blocker else ""))
    if blocker:
        log.warning(blocker)

    while not stop_event.is_set():
        if jobq.is_paused(con) or (settings.pause_on_battery and _on_battery()):
            if once:
                break
            stop_event.wait(idle_sleep)
            continue
        job = jobq.claim_next(con)
        if job is None:
            if once:
                break
            stop_event.wait(idle_sleep)
            continue
        t0 = time.monotonic()
        try:
            STEPS[job["step"]](con, job["media_id"], ctx, throttled(con, job["id"]))
            jobq.complete(con, job["id"])
            log.info("OK %s media=%s (%.1fs)", job["step"], job["media_id"], time.monotonic() - t0)
        except StepError as exc:
            # erreur « métier » (fichier absent...) : pas de nouvelle tentative automatique
            con.execute("UPDATE jobs SET attempts=? WHERE id=?", (jobq.MAX_ATTEMPTS, job["id"]))
            jobq.fail(con, job["id"], str(exc))
            log.warning("ERREUR %s media=%s : %s", job["step"], job["media_id"], exc)
        except Exception as exc:
            retry = jobq.fail(con, job["id"], f"{type(exc).__name__}: {exc}")
            log.error("ÉCHEC %s media=%s (nouvelle tentative=%s)\n%s", job["step"], job["media_id"], retry,
                      traceback.format_exc())
    con.close()
    log.info("Indexeur arrêté")


class IndexerProcess:
    """Pilote le processus d'indexation depuis l'interface."""

    def __init__(self, db_file: Path):
        self.db_file = str(db_file)
        self._ctx = mp.get_context("spawn")
        self._stop = None
        self._proc = None

    def start(self) -> None:
        if self.is_alive():
            return
        self._stop = self._ctx.Event()
        self._proc = self._ctx.Process(target=run_indexer, args=(self.db_file, self._stop),
                                       name="archivision-indexer", daemon=True)
        self._proc.start()

    def stop(self, timeout: float = 10) -> None:
        if self._proc is None:
            return
        self._stop.set()
        self._proc.join(timeout)
        if self._proc.is_alive():
            self._proc.terminate()
        self._proc = None

    def restart(self) -> None:
        self.stop()
        self.start()

    def is_alive(self) -> bool:
        return self._proc is not None and self._proc.is_alive()

    def pid(self) -> int | None:
        return self._proc.pid if self._proc else None

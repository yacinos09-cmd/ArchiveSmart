"""Comportements propres à l'exécutable Windows et au chargement des modèles."""
import sys

import pytest

from archivision.config import Settings, ensure_std_streams
from archivision.indexing import jobs as jobq
from archivision.indexing.steps import Context


def test_std_streams_restored_when_missing(home, monkeypatch):
    # Exécutable fenêtré : pas de console, sys.stderr vaut None
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    ensure_std_streams()
    assert sys.stdout is not None and sys.stderr is not None
    from tqdm import tqdm   # barres de progression utilisées par le téléchargement des modèles
    for _ in tqdm(range(3)):
        pass
    sys.stderr.write("ok\n")


def test_model_status_messages(con, monkeypatch):
    ctx = Context(Settings(), "cpu", con)
    assert ctx.transcriber.name == "fake"                    # ARCHIVISION_FAKE_ASR=1
    assert jobq.get_status(con).startswith("Modèle de transcription prêt")


def test_model_download_failure_is_explained(con, monkeypatch):
    monkeypatch.delenv("ARCHIVISION_FAKE_ASR")

    def boom(*a, **k):
        raise OSError("connexion impossible")

    import archivision.ai.transcriber as tr
    monkeypatch.setattr(tr, "make_transcriber", boom)
    ctx = Context(Settings(), "cpu", con)
    with pytest.raises(RuntimeError, match="faster-whisper-small"):
        ctx.transcriber
    assert "connexion impossible" in jobq.get_status(con)

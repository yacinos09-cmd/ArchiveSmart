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


def test_wav_loader_bypasses_pyav(home, tmp_path):
    """Le WAV extrait par FFmpeg est lu sans PyAV et accepté par faster-whisper (tableau float32 16 kHz)."""
    import subprocess

    import numpy as np

    from archivision.ai.transcriber import load_wav_16k_mono
    from archivision.infra import ffmpeg

    src = tmp_path / "ton.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
                    "-c:a", "aac", str(src)], check=True, capture_output=True)
    wav = tmp_path / "ton.wav"
    ffmpeg.extract_audio(src, wav)
    audio = load_wav_16k_mono(wav)
    assert audio.dtype == np.float32 and 2.9 * 16000 < len(audio) < 3.1 * 16000
    assert 0.1 < float(np.abs(audio).max()) <= 1.0
    # faster-whisper n'appelle son décodeur PyAV que pour un chemin de fichier, pas pour un tableau
    import inspect

    import faster_whisper.transcribe as fwt
    assert "if not isinstance(audio, np.ndarray)" in inspect.getsource(fwt)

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


def test_gpu_without_cuda_dlls_falls_back_to_cpu(monkeypatch):
    import archivision.ai.hardware as hw
    monkeypatch.setattr(hw, "cuda_devices", lambda: 1)
    monkeypatch.setattr(hw, "missing_cuda_dlls", lambda: ["cublas64_12.dll"])
    assert hw.resolve_profile("gpu_comfort") == "cpu"
    assert hw.resolve_profile("auto") in ("cpu",)
    assert "pack-GPU" in hw.gpu_blocker()
    monkeypatch.setattr(hw, "missing_cuda_dlls", lambda: [])
    monkeypatch.setattr(hw, "gpu_info", lambda: {"name": "RTX", "vram_total_gb": 12, "vram_free_gb": 11})
    assert hw.resolve_profile("auto") == "gpu_comfort"


def test_cuda_error_during_transcription_retries_on_cpu(con, admin, sample_video):
    """« Library cublas64_12.dll is not found » apparaît au premier calcul GPU : bascule et reprise sur CPU."""
    from archivision.ai.transcriber import FakeTranscriber
    from archivision.indexing.steps import step_probe, step_transcribe
    from archivision.services.library_service import LibraryService

    class BrokenGpu(FakeTranscriber):
        name = "gpu"

        def transcribe(self, *a, **k):
            yield from list(super().transcribe(*a, **k))[:1]      # un segment écrit avant la panne
            raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")

    lib = LibraryService(con, admin)
    lib.import_files(lib.scan(sample_video.parent))
    mid = lib.list_media()[0]["id"]
    ctx = Context(Settings(), "gpu_light", con)
    ctx._transcriber = BrokenGpu()
    step_probe(con, mid, ctx, lambda p: None)
    step_transcribe(con, mid, ctx, lambda p: None)
    assert ctx.profile == "cpu"
    assert "processeur" in jobq.get_status(con)
    starts = [s["start_ms"] for s in lib.segments(mid)]
    assert starts == [0, 5000, 10000]                           # pas de doublon du segment partiel
    # sur processeur, une erreur n'est plus « avalée »
    ctx._transcriber = BrokenGpu()
    with pytest.raises(RuntimeError, match="cublas"):
        step_transcribe(con, mid, ctx, lambda p: None)


def test_offline_uses_already_downloaded_model(tmp_path, monkeypatch):
    """Profil CPU (modèle « small ») hors ligne, mais « large-v3-turbo » déjà téléchargé : on l'utilise."""
    import faster_whisper

    from archivision.ai import transcriber as tr

    calls = []

    class FakeModel:
        def __init__(self, ref, device, compute_type, cpu_threads, download_root, local_files_only):
            calls.append((ref, local_files_only))
            if ref != "large-v3-turbo":
                raise OSError("Got: ConnectError: [Errno 11001] getaddrinfo failed")
            self.ref = ref

    monkeypatch.setattr(faster_whisper, "WhisperModel", FakeModel)
    monkeypatch.setattr(faster_whisper, "BatchedInferencePipeline", lambda model: model)
    t = tr.WhisperTranscriber("cpu", tmp_path, "auto")
    assert t.name.startswith("faster-whisper/large-v3-turbo/")
    assert calls[0] == ("small", True) and ("large-v3-turbo", True) in calls
    assert all(local for _, local in calls)                      # aucun téléchargement tenté

    # modèle choisi explicitement et absent : téléchargement, et l'erreur réseau remonte telle quelle
    calls.clear()
    with pytest.raises(OSError, match="getaddrinfo"):
        tr.WhisperTranscriber("cpu", tmp_path, "small")
    assert calls == [("small", True), ("small", False)]

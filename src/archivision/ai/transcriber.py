"""Transcription horodatée (faster-whisper), avec repli CPU et un moteur factice pour les tests."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator

from .hardware import PROFILES


@dataclass
class Word:
    start_ms: int
    end_ms: int
    word: str
    prob: float | None = None


@dataclass
class Segment:
    start_ms: int
    end_ms: int
    text: str
    lang: str | None = None
    confidence: float | None = None
    words: list[Word] = field(default_factory=list)


def load_wav_16k_mono(path: str | Path):
    """Lit le WAV PCM 16 bits mono 16 kHz produit par FFmpeg en tableau float32 [-1, 1].

    On passe ce tableau directement à faster-whisper, sans son décodeur PyAV : faster-whisper 1.2.x
    appelle av.open(metadata_errors=...), argument supprimé dans PyAV >= 15
    (« TypeError: open() got an unexpected keyword argument 'metadata_errors' »)."""
    import wave

    import numpy as np

    with wave.open(str(path), "rb") as w:
        if w.getsampwidth() != 2 or w.getnchannels() != 1 or w.getframerate() != 16000:
            raise ValueError(f"WAV inattendu ({w.getnchannels()} canaux, {w.getframerate()} Hz, "
                             f"{8 * w.getsampwidth()} bits) : 16 kHz mono 16 bits requis.")
        frames = w.readframes(w.getnframes())
    return np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0


class Transcriber:
    name = "base"

    def transcribe(self, wav_path: str | Path, duration_ms: int | None = None,
                   language: str | None = None,
                   on_progress: Callable[[float], None] | None = None) -> Iterator[Segment]:
        raise NotImplementedError


class WhisperTranscriber(Transcriber):
    """faster-whisper (CTranslate2). Les modèles sont téléchargés une fois dans `models_dir`
    ou lus depuis `models_dir/faster-whisper-<nom>` pour une installation hors ligne."""

    def __init__(self, profile: str, models_dir: Path, model_name: str = "auto", cpu_threads: int = 4):
        from faster_whisper import BatchedInferencePipeline, WhisperModel

        default_model, device, compute_type, self.batch_size = PROFILES[profile]
        name = default_model if model_name in ("", "auto") else model_name
        local = models_dir / f"faster-whisper-{name}"
        model_ref = str(local) if local.exists() else name
        self.name = f"faster-whisper/{name}/{compute_type}"
        try:
            model = WhisperModel(model_ref, device=device, compute_type=compute_type,
                                 cpu_threads=cpu_threads, download_root=str(models_dir))
        except Exception:
            if device != "cuda":
                raise
            # Repli CPU : pilote CUDA absent, cuDNN manquant, VRAM insuffisante...
            fallback, _, ctype, self.batch_size = PROFILES["cpu"]
            name = fallback if model_name in ("", "auto") else model_name
            model = WhisperModel(name, device="cpu", compute_type=ctype, cpu_threads=cpu_threads,
                                 download_root=str(models_dir))
            self.name = f"faster-whisper/{name}/{ctype} (repli CPU)"
        self.pipe = BatchedInferencePipeline(model=model)

    def transcribe(self, wav_path, duration_ms=None, language=None, on_progress=None):
        segments, info = self.pipe.transcribe(
            load_wav_16k_mono(wav_path), batch_size=self.batch_size, word_timestamps=True, vad_filter=True,
            language=None if language in (None, "", "auto") else language)
        total = duration_ms or int((info.duration or 0) * 1000) or 1
        for s in segments:
            seg = Segment(
                start_ms=int(s.start * 1000), end_ms=int(s.end * 1000), text=s.text.strip(),
                lang=info.language, confidence=float(s.avg_logprob),
                words=[Word(int(w.start * 1000), int(w.end * 1000), w.word.strip(), float(w.probability))
                       for w in (s.words or [])])
            if on_progress:
                on_progress(min(1.0, seg.end_ms / total))
            if seg.text:
                yield seg


class FakeTranscriber(Transcriber):
    """Moteur de démonstration (ARCHIVISION_FAKE_ASR=1) : texte fixe toutes les 5 s, sans modèle."""
    name = "fake"
    PHRASES = [
        "Bienvenue dans les archives de la rédaction.",
        "Le port accueille aujourd'hui un nouveau navire.",
        "Les enfants de l'école visitent l'hôpital régional.",
        "Le budget de l'année prochaine a été présenté au conseil.",
    ]

    def transcribe(self, wav_path, duration_ms=None, language=None, on_progress=None):
        total = duration_ms or 20000
        t, i = 0, 0
        while t < total:
            end = min(total, t + 5000)
            text = self.PHRASES[i % len(self.PHRASES)]
            words = text.split()
            step = (end - t) // max(1, len(words))
            yield Segment(t, end, text, "fr", -0.1,
                          [Word(t + k * step, t + (k + 1) * step, w, 0.99) for k, w in enumerate(words)])
            if on_progress:
                on_progress(end / total)
            t, i = end, i + 1


def make_transcriber(profile: str, models_dir: Path, model_name: str = "auto", cpu_threads: int = 4) -> Transcriber:
    if os.environ.get("ARCHIVISION_FAKE_ASR") == "1":
        return FakeTranscriber()
    return WhisperTranscriber(profile, models_dir, model_name, cpu_threads)

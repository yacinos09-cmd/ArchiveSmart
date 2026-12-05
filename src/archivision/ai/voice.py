"""Voix : signature vocale (CAM++, ONNX), regroupement des passages en intervenants, comparaison."""
from __future__ import annotations

import os

import numpy as np

from .vision import l2norm

SAMPLE_RATE = 16000


def fbank(samples: np.ndarray, sr: int = SAMPLE_RATE, n_mels: int = 80) -> np.ndarray:
    """Banc de filtres Mel (log) au format Kaldi attendu par CAM++, moyenne retirée (« global-mean »).

    Réglages identiques à sherpa-onnx / kaldi-native-fbank : trames de 25 ms toutes les 10 ms sans couper les
    bords (snip_edges=false, échantillons réfléchis), retrait de la composante continue, préaccentuation 0,97,
    fenêtre de Povey, FFT 512, 80 bandes Mel de 20 à 7 600 Hz, puissance, logarithme."""
    x = np.asarray(samples, np.float64)
    fl, fs = int(sr * 0.025), int(sr * 0.010)
    n_frames = max(1, (len(x) + fs // 2) // fs)
    starts = np.arange(n_frames) * fs + fs // 2 - fl // 2
    idx = starts[:, None] + np.arange(fl)[None, :]
    n = max(1, len(x))
    if len(x) == 0:
        x = np.zeros(1)
    idx = np.where(idx < 0, -idx - 1, idx)                  # réflexion aux bords (comme Kaldi)
    idx = np.where(idx >= n, 2 * n - 1 - idx, idx)
    frames = x[np.clip(idx, 0, n - 1)]
    frames = frames - frames.mean(axis=1, keepdims=True)
    frames[:, 1:] -= 0.97 * frames[:, :-1].copy()
    frames[:, 0] -= 0.97 * frames[:, 0]
    frames *= (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(fl) / (fl - 1))) ** 0.85
    nfft = 1 << (fl - 1).bit_length()
    power = np.abs(np.fft.rfft(frames, nfft)) ** 2
    mel = lambda f: 1127.0 * np.log(1.0 + f / 700.0)       # noqa: E731
    centers = np.linspace(mel(20.0), mel(sr / 2 - 400.0), n_mels + 2)
    fft_mel = mel(np.arange(nfft // 2 + 1) * sr / nfft)
    left, center, right = centers[:-2, None], centers[1:-1, None], centers[2:, None]
    w = np.maximum(0.0, np.minimum((fft_mel - left) / (center - left), (right - fft_mel) / (right - center)))
    w[:, -1] = 0.0                                          # Kaldi n'utilise pas la case de Nyquist
    feats = np.log(np.maximum(power @ w.T, np.finfo(np.float32).eps))
    return (feats - feats.mean(axis=0)).astype(np.float32)


class VoiceEmbedder:
    """Signature vocale CAM++ (512 valeurs, normalisée) : produit scalaire = similarité (même voix ≳ 0,45).
    Le modèle ONNX est exécuté avec ONNX Runtime, comme les autres modèles de l'application."""
    name = "campplus-voxceleb"
    dim = 512

    def __init__(self, threads: int = 2, model=None):
        import onnxruntime as ort

        from .model_files import voice_model

        so = ort.SessionOptions()
        so.intra_op_num_threads = max(1, threads)
        self.sess = ort.InferenceSession(str(model or voice_model()), so, providers=["CPUExecutionProvider"])
        self._in = self.sess.get_inputs()[0].name

    def embed(self, samples: np.ndarray, max_s: float = 20.0) -> np.ndarray:
        """`samples` : audio mono 16 kHz en float32 (-1..1). Au-delà de `max_s`, seul le milieu est utilisé."""
        n = int(max_s * SAMPLE_RATE)
        if len(samples) > n:
            mid = (len(samples) - n) // 2
            samples = samples[mid:mid + n]
        out = self.sess.run(None, {self._in: fbank(samples)[None]})[0][0]
        return l2norm(out)


class FakeVoiceEmbedder:
    """Moteur de démonstration (ARCHIVISION_FAKE_VOICE=1) : la « voix » est la hauteur du son (fréquence
    dominante), ce qui suffit à tester le pipeline avec des sons de synthèse."""
    name = "fake-pitch"
    dim = 16

    def embed(self, samples, max_s=20.0):
        if len(samples) < 256:
            return l2norm(np.ones(self.dim, np.float32))
        spec = np.abs(np.fft.rfft(samples[: SAMPLE_RATE * 2] * np.hanning(min(len(samples), SAMPLE_RATE * 2))))
        freq = np.argmax(spec[1:]) + 1
        hz = freq * SAMPLE_RATE / (2 * (len(spec) - 1))
        v = np.exp(-0.5 * ((np.arange(self.dim) * 60 + 100 - hz) / 40) ** 2) + 1e-3
        return l2norm(v.astype(np.float32))


def make_voice_embedder(threads: int = 2):
    if os.environ.get("ARCHIVISION_FAKE_VOICE") == "1":
        return FakeVoiceEmbedder()
    return VoiceEmbedder(threads)


def cluster_speakers(vecs: np.ndarray, durations: np.ndarray, threshold: float = 0.45,
                     min_dur: float = 1.0) -> np.ndarray:
    """Regroupe les passages d'une vidéo par voix. Renvoie un numéro d'intervenant (0, 1, 2…) par passage.

    1. Les passages assez longs (≥ `min_dur` s, signature fiable) forment les groupes, du plus long au plus court :
       chacun rejoint le groupe le plus proche si la similarité dépasse `threshold`, sinon en crée un.
    2. Deux groupes dont les centres se ressemblent au-delà du seuil sont fusionnés.
    3. Tous les passages (y compris les courts) sont rattachés au groupe le plus proche.
    """
    n = len(vecs)
    if n == 0:
        return np.zeros(0, np.int64)
    vecs = l2norm(vecs)
    order = [i for i in np.argsort(-durations) if durations[i] >= min_dur] or [int(np.argmax(durations))]
    sums: list[np.ndarray] = []
    for i in order:
        if sums:
            cents = l2norm(np.stack(sums))
            sims = cents @ vecs[i]
            j = int(np.argmax(sims))
            if sims[j] >= threshold:
                sums[j] = sums[j] + vecs[i] * durations[i]
                continue
        sums.append(vecs[i] * max(durations[i], 0.1))
    cents = l2norm(np.stack(sums))
    merged = True
    while merged and len(cents) > 1:                         # fusion des groupes trop proches
        merged = False
        s = cents @ cents.T
        np.fill_diagonal(s, -1)
        a, b = np.unravel_index(int(np.argmax(s)), s.shape)
        if s[a, b] >= threshold:
            sums[a] = sums[a] + sums[b]
            del sums[b]
            cents = l2norm(np.stack(sums))
            merged = True
    labels = np.argmax(vecs @ cents.T, axis=1)
    # numérotation dans l'ordre d'apparition : « Intervenant 1 » est le premier qui parle
    first: dict[int, int] = {}
    for lab in labels:
        first.setdefault(int(lab), len(first))
    return np.array([first[int(x)] for x in labels], np.int64)

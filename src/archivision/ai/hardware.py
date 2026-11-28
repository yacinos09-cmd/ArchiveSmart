"""Détection du matériel et choix du profil d'inférence."""
from __future__ import annotations

import os

import psutil

PROFILES = {
    # profil: (modèle Whisper, device, compute_type, batch_size)
    "gpu_comfort": ("large-v3-turbo", "cuda", "float16", 16),
    "gpu_light": ("large-v3-turbo", "cuda", "int8_float16", 8),
    "cpu": ("small", "cpu", "int8", 4),
}
PROFILE_LABELS = {
    "gpu_comfort": "GPU confort (≥ 10 Go de VRAM)",
    "gpu_light": "GPU léger (4 à 10 Go de VRAM)",
    "cpu": "Processeur seul",
}


def register_cuda_dlls() -> None:
    """Windows : rend visibles les DLL CUDA/cuDNN installées par pip (nvidia-cublas-cu12, nvidia-cudnn-cu12)
    ou copiées dans le dossier `cuda` à côté de l'exécutable. Sans effet ailleurs."""
    import sys
    from pathlib import Path

    if sys.platform != "win32":
        return
    from ..config import app_dir

    candidates = [app_dir() / "cuda"]
    try:
        import nvidia  # paquet d'espace de noms des roues NVIDIA

        for base in getattr(nvidia, "__path__", []):
            candidates += [p for p in Path(base).glob("*/bin")]
    except ImportError:
        pass
    for d in candidates:
        if d.is_dir():
            try:
                os.add_dll_directory(str(d))
                os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")
            except OSError:
                pass


def cuda_devices() -> int:
    try:
        import ctranslate2

        return ctranslate2.get_cuda_device_count()
    except Exception:
        return 0


def gpu_info() -> dict | None:
    if cuda_devices() == 0:
        return None
    try:
        import pynvml

        pynvml.nvmlInit()
        h = pynvml.nvmlDeviceGetHandleByIndex(0)
        name = pynvml.nvmlDeviceGetName(h)
        mem = pynvml.nvmlDeviceGetMemoryInfo(h)
        return {"name": name.decode() if isinstance(name, bytes) else name,
                "vram_total_gb": mem.total / 2**30, "vram_free_gb": mem.free / 2**30}
    except Exception:
        return {"name": "GPU CUDA", "vram_total_gb": None, "vram_free_gb": None}


def detect_profile() -> str:
    info = gpu_info()
    if info is None:
        return "cpu"
    vram = info.get("vram_total_gb")
    if vram is None:
        return "gpu_light"
    if vram >= 10:
        return "gpu_comfort"
    return "gpu_light" if vram >= 4 else "cpu"


def resolve_profile(setting: str) -> str:
    if setting in PROFILES:
        if setting != "cpu" and cuda_devices() == 0:
            return "cpu"  # repli propre si le GPU n'est plus disponible
        return setting
    return detect_profile()


def system_summary() -> dict:
    vm = psutil.virtual_memory()
    return {
        "cpu_count": os.cpu_count(),
        "ram_total_gb": round(vm.total / 2**30, 1),
        "gpu": gpu_info(),
        "profile": detect_profile(),
    }

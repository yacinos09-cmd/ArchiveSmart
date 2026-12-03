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
    from ..config import app_dir, data_root

    # « pack GPU » décompressé à côté de l'exécutable ou dans C:\ProgramData\ArchiVision\cuda
    candidates = [app_dir() / "cuda", data_root() / "cuda"]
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


CUDA_DLLS = ("cublas64_12.dll", "cublasLt64_12.dll", "cudnn64_9.dll")
GPU_PACK_HINT = ("Pour utiliser la carte NVIDIA, téléchargez « ArchiVision-pack-GPU-CUDA12 » (onglet Actions "
                 "ou Releases du projet) et décompressez son dossier « cuda » dans C:\\ProgramData\\ArchiVision\\.")


def missing_cuda_dlls() -> list[str]:
    """Bibliothèques NVIDIA (cuBLAS, cuDNN 9) nécessaires à CTranslate2 sur GPU et introuvables (Windows)."""
    import sys

    if sys.platform != "win32":
        return []
    import ctypes

    register_cuda_dlls()
    missing = []
    for dll in CUDA_DLLS:
        try:
            ctypes.WinDLL(dll)
        except OSError:
            missing.append(dll)
    return missing


def gpu_blocker() -> str | None:
    """Raison pour laquelle un GPU NVIDIA présent ne peut pas servir, ou None."""
    if cuda_devices() == 0:
        return None
    missing = missing_cuda_dlls()
    if missing:
        return f"GPU NVIDIA détecté mais bibliothèques CUDA absentes ({', '.join(missing)}). {GPU_PACK_HINT}"
    return None


def resolve_profile(setting: str) -> str:
    """Profil réellement utilisable : repli propre sur le processeur si le GPU ne peut pas servir."""
    profile = setting if setting in PROFILES else detect_profile()
    if profile != "cpu" and (cuda_devices() == 0 or gpu_blocker()):
        return "cpu"
    return profile


def machine_label() -> str:
    """Description courte du processeur (affichée dans les réglages)."""
    import platform
    import sys

    if sys.platform == "darwin":
        chip = "Apple Silicon" if platform.machine() == "arm64" else "Mac Intel"
        try:
            import subprocess

            brand = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True,
                                   timeout=5).stdout.strip()
            chip = brand or chip
        except (OSError, ValueError):
            pass
        return chip
    return platform.processor() or platform.machine()


def system_summary() -> dict:
    vm = psutil.virtual_memory()
    return {
        "machine": machine_label(),
        "cpu_count": os.cpu_count(),
        "ram_total_gb": round(vm.total / 2**30, 1),
        "gpu": gpu_info(),
        "gpu_blocker": gpu_blocker(),
        "profile": detect_profile(),
    }

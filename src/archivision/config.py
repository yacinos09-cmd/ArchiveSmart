"""Chemins de l'application et réglages persistants."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

APP_NAME = "ArchiVision"


def data_root() -> Path:
    """Dossier de la bibliothèque partagée de la machine.

    Windows : %PROGRAMDATA%\\ArchiVision ; ailleurs : ~/.archivision.
    La variable ARCHIVISION_HOME permet de le déplacer (tests, disque dédié).
    """
    override = os.environ.get("ARCHIVISION_HOME")
    if override:
        root = Path(override)
    elif sys.platform == "win32":
        root = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / APP_NAME
    else:
        root = Path.home() / ".archivision"
    for sub in ("cache/thumbs", "cache/audio", "cache/proxies", "models", "exports", "logs"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    return root


def db_path() -> Path:
    return data_root() / "library.db"


def app_dir() -> Path:
    """Dossier de l'exécutable (PyInstaller) ou racine du projet en développement."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parents[2]


@dataclass
class Settings:
    hardware_profile: str = "auto"          # auto | gpu_comfort | gpu_light | cpu
    whisper_model: str = "auto"             # auto | large-v3-turbo | medium | small | base
    language: str = "auto"                  # auto ou code ISO (fr, en, ar...)
    cpu_threads: int = max(1, (os.cpu_count() or 4) // 2)
    max_parallel_jobs: int = 1
    low_priority: bool = True
    pause_on_battery: bool = True
    thumbs_every_s: int = 10
    extra: dict = field(default_factory=dict)

    @classmethod
    def load(cls) -> "Settings":
        path = data_root() / "settings.json"
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                known = {k: v for k, v in raw.items() if k in cls.__dataclass_fields__}
                return cls(**known)
            except (OSError, ValueError, TypeError):
                pass
        return cls()

    def save(self) -> None:
        path = data_root() / "settings.json"
        path.write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False), encoding="utf-8")

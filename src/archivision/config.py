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

    Windows : %PROGRAMDATA%\\ArchiVision ; macOS : /Users/Shared/ArchiVision (partagé par les comptes du Mac) ;
    ailleurs : ~/.archivision. La variable ARCHIVISION_HOME permet de le déplacer (tests, disque dédié).
    """
    override = os.environ.get("ARCHIVISION_HOME")
    if override:
        root = Path(override)
    elif sys.platform == "win32":
        root = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / APP_NAME
    elif sys.platform == "darwin":
        root = Path("/Users/Shared") / APP_NAME
    else:
        root = Path.home() / ".archivision"
    for sub in ("cache/thumbs", "cache/audio", "cache/proxies", "models", "exports", "logs"):
        d = root / sub
        if not d.is_dir():
            d.mkdir(parents=True, exist_ok=True)
            if sys.platform == "darwin" and not override:
                share_path(root, d.parent, d)
    return root


def share_path(*paths: Path) -> None:
    """macOS : la bibliothèque de /Users/Shared doit rester modifiable par tous les comptes du Mac
    (équivalent du dossier ProgramData ouvert en écriture par l'installeur Windows). Les droits d'accès
    aux vidéos restent gérés par les comptes ArchiVision."""
    if sys.platform != "darwin":
        return
    for p in paths:
        try:
            os.chmod(p, 0o777 if p.is_dir() else 0o666)
        except OSError:
            pass


def ensure_std_streams() -> None:
    """Exécutable fenêtré (PyInstaller, console=False) : sys.stdout/sys.stderr valent None.
    Toute bibliothèque qui y écrit (barres de progression du téléchargement des modèles, avertissements)
    planterait ; on les redirige vers logs/console.log."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        stream = open(data_root() / "logs" / "console.log", "a", encoding="utf-8", buffering=1)
    except OSError:
        stream = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream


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
    analyze_scenes_default: bool = False    # phase 2 : options pré-cochées à l'import
    analyze_faces_default: bool = False
    frame_every_s: int = 2                  # une image analysée toutes les N secondes
    visual_threshold: float = 0.07          # similarité SigLIP minimale (calibrée en CI : bonnes images ≥ 0,075)
    face_threshold: float = 0.40            # similarité SFace minimale (OpenCV conseille 0,363)
    analyze_ocr_default: bool = False       # phase 3 : texte à l'écran
    ocr_every_s: int = 4                    # lecture du texte à l'écran toutes les N secondes
    analyze_voices_default: bool = False    # phase 3 : intervenants et voix
    voice_threshold: float = 0.45           # similarité CAM++ minimale : même voix (mesurée : ≥ 0,48 / ≤ 0,43)
    speaker_threshold: float = 0.45         # regroupement des passages d'une vidéo en intervenants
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

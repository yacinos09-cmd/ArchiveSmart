# PyInstaller — exécutable Windows en mode dossier (démarrage rapide, compatible Inno Setup)
# Utilisation (depuis la racine du projet) :  pyinstaller packaging\archivision.spec --noconfirm
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

ROOT = Path(SPECPATH).parent
SRC = ROOT / "src" / "archivision"

datas = [
    (str(SRC / "infra" / "migrations" / "*.sql"), "archivision/infra/migrations"),
    (str(SRC / "ui" / "resources"), "archivision/ui/resources"),
]
datas += collect_data_files("faster_whisper")          # modèle VAD Silero (assets)
binaries = collect_dynamic_libs("ctranslate2")
binaries += collect_dynamic_libs("onnxruntime")
ffmpeg_dir = ROOT / "vendor" / "ffmpeg"
if ffmpeg_dir.exists():
    datas.append((str(ffmpeg_dir), "vendor/ffmpeg"))
models_dir = ROOT / "vendor" / "models"          # YuNet + SFace (visages), téléchargés par la CI
if models_dir.exists():
    datas.append((str(models_dir), "vendor/models"))
datas += collect_data_files("tokenizers")

a = Analysis(
    [str(SRC / "__main__.py")],
    pathex=[str(ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=["archivision.infra.migrations", "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets"],
    excludes=["tkinter", "matplotlib", "IPython"],
    noarchive=False,
)
pyz = PYZ(a.pure)
icon = SRC / "ui" / "resources" / "archivision.ico"
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="ArchiVision",
    console=False,
    icon=str(icon) if icon.exists() else None,
    version=None,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="ArchiVision")

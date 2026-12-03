# PyInstaller — Windows : exécutable en mode dossier (compatible Inno Setup) ; macOS : application ArchiVision.app
# Utilisation (depuis la racine du projet) :  pyinstaller packaging/archivision.spec --noconfirm
import sys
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
    if sys.platform == "darwin":
        # exécutables Mach-O : rangés avec les bibliothèques (Contents/Frameworks) pour la signature de l'app
        binaries += [(str(f), "vendor/ffmpeg") for f in ffmpeg_dir.iterdir() if f.name in ("ffmpeg", "ffprobe")]
        datas += [(str(f), "vendor/ffmpeg") for f in ffmpeg_dir.iterdir() if f.suffix == ".txt"]
    else:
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
    icon=str(icon) if icon.exists() and sys.platform == "win32" else None,   # Mac : icône portée par le .app
    version=None,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="ArchiVision")

if sys.platform == "darwin":
    import re

    VERSION = re.search(r'^version = "(.+)"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.M).group(1)
    try:
        import PIL  # noqa: F401  (PyInstaller convertit l'icône .ico en .icns avec Pillow)
        mac_icon = str(icon) if icon.exists() else None
    except ImportError:
        mac_icon = None
    app = BUNDLE(
        coll,
        name="ArchiVision.app",
        icon=mac_icon,
        bundle_identifier="org.archivision.app",
        version=VERSION,
        info_plist={
            "CFBundleName": "ArchiVision",
            "CFBundleDisplayName": "ArchiVision",
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "CFBundleDevelopmentRegion": "fr",
            "LSApplicationCategoryType": "public.app-category.video",
            "LSMinimumSystemVersion": "13.0",
            "NSHighResolutionCapable": True,
            "NSRequiresAquaSystemAppearance": False,
            "NSHumanReadableCopyright": "ArchiVision",
            # Accès demandés par macOS lors de l'import depuis ces emplacements
            "NSDesktopFolderUsageDescription": "ArchiVision indexe les vidéos que vous importez depuis le Bureau.",
            "NSDocumentsFolderUsageDescription": "ArchiVision indexe les vidéos que vous importez depuis Documents.",
            "NSDownloadsFolderUsageDescription": "ArchiVision indexe les vidéos que vous importez depuis Téléchargements.",
            "NSRemovableVolumesUsageDescription": "ArchiVision lit les vidéos des disques externes que vous importez.",
            "NSNetworkVolumesUsageDescription": "ArchiVision lit les vidéos des partages réseau que vous importez.",
        },
    )

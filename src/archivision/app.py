"""Point d'entrée de l'application ArchiVision."""
from __future__ import annotations

import logging
import multiprocessing
import sys


def selftest() -> int:
    """`ArchiVision.exe --selftest` : vérifie l'exécutable sans interface (utilisé par la CI).
    Code de sortie 0 = OK ; le détail est écrit dans selftest.log à côté de l'exécutable ou du dossier courant."""
    import os
    import tempfile
    import traceback
    from pathlib import Path

    log_lines = []
    code = 0
    try:
        os.environ["ARCHIVISION_HOME"] = tempfile.mkdtemp(prefix="archivision-selftest-")
        from .config import db_path
        from .infra import ffmpeg
        from .infra.db import connect, migrate
        from .services.auth_service import create_first_admin, login, seed_roles

        con = connect(db_path())
        log_lines.append(f"migrations: v{migrate(con)}")
        seed_roles(con)
        create_first_admin(con, "selftest", "Selftest123!")
        log_lines.append(f"login admin: {login(con, 'selftest', 'Selftest123!').is_admin}")
        log_lines.append(f"ffmpeg: {ffmpeg.binary('ffmpeg')}")
        log_lines.append(f"ffprobe: {ffmpeg.binary('ffprobe')}")
        log_lines.append(f"encodeur H.264: {ffmpeg.h264_encoder()}")
        import ctranslate2
        import faster_whisper
        log_lines.append(f"faster-whisper {faster_whisper.__version__}, ctranslate2 {ctranslate2.__version__}, "
                         f"CUDA: {ctranslate2.get_cuda_device_count()}")
        import cv2
        from .ai.vision import FaceAnalyzer
        FaceAnalyzer()
        log_lines.append(f"OpenCV {cv2.__version__}, visages YuNet + SFace OK")
        import onnxruntime
        import tokenizers
        log_lines.append(f"onnxruntime {onnxruntime.__version__}, tokenizers {tokenizers.__version__}")
        import numpy as np
        from .ai.ocr import OcrEngine
        from .ai.voice import VoiceEmbedder
        ocr = OcrEngine(threads=1)
        img = np.full((120, 400, 3), 255, np.uint8)
        cv2.putText(img, "ARCHIVES 2016", (10, 75), cv2.FONT_HERSHEY_DUPLEX, 1.5, (0, 0, 0), 2)
        read = " ".join(t.text for t in ocr.read(img))
        log_lines.append(f"texte à l'écran OK (lu : « {read} »)")
        voice = VoiceEmbedder(threads=1).embed(np.sin(np.arange(32000) / 8).astype(np.float32) * 0.1)
        log_lines.append(f"voix OK (signature {voice.shape[0]} valeurs)")
        import PySide6.QtMultimedia
        import PySide6.QtWidgets
        log_lines.append(f"Qt {PySide6.QtWidgets.__name__}, {PySide6.QtMultimedia.__name__}")
        log_lines.append("PySide6 OK")
        log_lines.append("SELFTEST OK")
    except Exception:
        code = 1
        log_lines.append(traceback.format_exc())
    target = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path.cwd()
    try:
        (target / "selftest.log").write_text("\n".join(log_lines), encoding="utf-8")
    except OSError:
        pass
    print("\n".join(log_lines))
    return code


def main() -> int:
    from .config import ensure_std_streams

    ensure_std_streams()
    multiprocessing.freeze_support()        # indispensable pour l'exécutable PyInstaller (processus indexeur)
    if "--selftest" in sys.argv:
        return selftest()

    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QDialog

    from .config import APP_NAME, data_root, db_path
    from .indexing.supervisor import IndexerProcess
    from .infra.db import connect, migrate
    from .services.auth_service import needs_first_admin, seed_roles
    from .ui.common import RESOURCES
    from .ui.context import AppContext
    from .ui.login_dialog import FirstRunDialog, LoginDialog
    from .ui.main_window import MainWindow

    logging.basicConfig(filename=str(data_root() / "logs" / "app.log"), level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_NAME)
    app.setStyle("Fusion")
    qss = RESOURCES / "theme.qss"
    if qss.exists():
        app.setStyleSheet(qss.read_text(encoding="utf-8"))
    icon = RESOURCES / "archivision.ico"
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))

    con = connect(db_path())
    migrate(con)
    seed_roles(con)
    if needs_first_admin(con) and FirstRunDialog(con).exec() != QDialog.Accepted:
        return 0
    login = LoginDialog(con)
    if login.exec() != QDialog.Accepted or login.session is None:
        return 0

    ctx = AppContext(db_path(), con, login.session, IndexerProcess(db_path()))
    ctx.indexer.start()
    win = MainWindow(ctx)
    win.show()
    code = app.exec()
    ctx.indexer.stop()
    con.close()
    return code


if __name__ == "__main__":
    sys.exit(main())

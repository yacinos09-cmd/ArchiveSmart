"""Utilitaires partagés par les écrans."""
from __future__ import annotations

import sys
import traceback
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt, QThread, Signal
from PySide6.QtGui import QAbstractTextDocumentLayout, QPalette, QPixmap, QPixmapCache, QTextDocument
from PySide6.QtWidgets import QMessageBox, QStyle, QStyledItemDelegate, QStyleOptionViewItem

from ..services.auth_service import AuthError
from ..services.authorization import PermissionDenied

RESOURCES = Path(__file__).resolve().parent / "resources"
# Raccourci de la barre de recherche : Qt traduit « Ctrl » en touche Commande sur Mac
SEARCH_SHORTCUT = "⌘K" if sys.platform == "darwin" else "Ctrl+K"


def fmt_ms(ms: int | None, with_tenths: bool = True) -> str:
    ms = max(0, int(ms or 0))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, r = divmod(rem, 1000)
    base = f"{h:02d}:{m:02d}:{s:02d}"
    return f"{base}.{r // 100}" if with_tenths else base


def fmt_size(n: int | None) -> str:
    n = float(n or 0)
    for unit in ("o", "Ko", "Mo", "Go", "To"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "o" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} Po"


STATUS_LABELS = {"new": "En attente", "indexing": "Indexation…", "indexed": "Indexée",
                 "error": "Erreur", "missing": "Introuvable"}


def thumb(path: str | None, width: int = 160) -> QPixmap | None:
    if not path:
        return None
    key = f"{path}@{width}"
    pm = QPixmapCache.find(key)
    if pm is None or pm.isNull():
        pm = QPixmap(path)
        if pm.isNull():
            return None
        pm = pm.scaledToWidth(width, Qt.SmoothTransformation)
        QPixmapCache.insert(key, pm)
    return pm


REVEAL_LABEL = "Afficher dans le Finder" if sys.platform == "darwin" else "Ouvrir le dossier du fichier"


def reveal_command(path: Path) -> list[str] | str:
    """Commande qui ouvre le dossier du fichier en le sélectionnant (Explorateur Windows, Finder)."""
    if sys.platform == "win32":
        # explorer attend « /select,"chemin" » en une seule chaîne (chemins avec espaces ou accents)
        return f'explorer /select,"{Path(path)}"'
    if sys.platform == "darwin":
        return ["open", "-R", str(path)]
    return ["xdg-open", str(Path(path).parent)]


def reveal_in_folder(path: Path) -> None:
    import subprocess

    subprocess.Popen(reveal_command(path), close_fds=True)


def show_error(parent, exc: BaseException | str, title: str = "ArchiVision") -> None:
    if isinstance(exc, (AuthError, PermissionDenied, ValueError, FileNotFoundError)):
        QMessageBox.warning(parent, title, str(exc))
    elif isinstance(exc, str):
        QMessageBox.warning(parent, title, exc)
    else:
        box = QMessageBox(QMessageBox.Critical, title, f"Erreur inattendue : {exc}", parent=parent)
        box.setDetailedText("".join(traceback.format_exception(exc)))
        box.exec()


class Worker(QThread):
    """Exécute fn(worker) hors du fil de l'interface. fn peut appeler worker.progress.emit(i, n, texte)."""
    progress = Signal(int, int, str)
    done = Signal(object)
    failed = Signal(object)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.fn = fn

    def run(self):
        try:
            self.done.emit(self.fn(self))
        except Exception as exc:  # renvoyé au fil de l'interface
            self.failed.emit(exc)


class HtmlDelegate(QStyledItemDelegate):
    """Affiche du HTML simple (<b>…</b>) dans une cellule : extraits surlignés."""

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        html = opt.text
        opt.text = ""
        style = opt.widget.style() if opt.widget else None
        if style:
            style.drawControl(QStyle.CE_ItemViewItem, opt, painter, opt.widget)
        doc = QTextDocument()
        doc.setDefaultFont(opt.font)
        color = opt.palette.color(QPalette.HighlightedText if opt.state & QStyle.State_Selected else QPalette.Text)
        doc.setHtml(f"<span style='color:{color.name()}'>{html.replace('<b>', '<b style=\"color:#ffcc55\">')}</span>")
        doc.setTextWidth(opt.rect.width() - 8)
        painter.save()
        painter.translate(opt.rect.left() + 4, opt.rect.top() + max(0, (opt.rect.height() - doc.size().height()) / 2))
        ctx = QAbstractTextDocumentLayout.PaintContext()
        doc.documentLayout().draw(painter, ctx)
        painter.restore()

    def sizeHint(self, option, index):
        doc = QTextDocument()
        doc.setHtml(index.data() or "")
        doc.setTextWidth(max(200, option.rect.width()))
        return QSize(int(doc.idealWidth()), int(doc.size().height()) + 8)


def set_primary(button, primary: bool = True):
    button.setProperty("primary", primary)
    button.style().unpolish(button)
    button.style().polish(button)
    return button


def rectf(r) -> QRectF:
    return QRectF(r)

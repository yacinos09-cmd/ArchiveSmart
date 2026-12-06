"""Écran Recherche : résultats horodatés, ouverture au timecode, export CSV."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
                               QMenu, QPushButton, QTableView, QVBoxLayout, QWidget)

from ..services.export_service import ExportService
from ..services.search_service import SearchService
from .common import REVEAL_LABEL, SEARCH_SHORTCUT, HtmlDelegate, fmt_ms, reveal_in_folder, show_error, thumb
from .context import AppContext

HELP = ("Astuces : <b>\"phrase exacte\"</b> · <b>-mot</b> pour exclure · <b>dit:</b> parole seule · "
        "<b>voir:</b> images seules (ex. voir: foule devant un hôpital) · <b>texte:</b> texte affiché à l'écran "
        "(bandeaux, titres) · <b>personne:</b>\"Nom\" (visage et voix) · "
        "<b>projet:</b>JT · <b>lieu:</b>Djibouti · <b>langue:</b>fr · <b>date:</b>2015..2018 · <b>tag:</b>…")
COLS = ["", "Vidéo", "Timecode", "Extrait", "Type"]


class HitModel(QAbstractTableModel):
    def __init__(self):
        super().__init__()
        self.hits = []

    def set_hits(self, hits):
        self.beginResetModel()
        self.hits = hits
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.hits)

    def columnCount(self, parent=QModelIndex()):
        return len(COLS)

    def headerData(self, s, o, role=Qt.DisplayRole):
        return COLS[s] if o == Qt.Horizontal and role == Qt.DisplayRole else None

    def data(self, index, role=Qt.DisplayRole):
        h = self.hits[index.row()]
        c = index.column()
        if role == Qt.DecorationRole and c == 0:
            return thumb(h.thumb, 112)
        if role == Qt.DisplayRole:
            if c == 1:
                extra = " · ".join(x for x in (h.project, h.shot_date) if x)
                return f"{h.title}\n{extra}" if extra else h.title
            if c == 2:
                if h.kind == "métadonnées":
                    return "—"
                rng = f"{fmt_ms(h.start_ms)}"
                unit = "images" if h.kind in ("image", "personne") else "passages"
                return rng + (f"\n({h.n_hits} {unit})" if h.n_hits > 1 else "")
            if c == 3:
                return h.snippet
            if c == 4:
                return h.kind.capitalize()
        if role == Qt.ToolTipRole:
            return h.file_name
        return None


class SearchView(QWidget):
    open_media = Signal(int, int, str)

    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self.query = ""
        self.filters: dict = {}
        lay = QVBoxLayout(self)
        tips = QLabel(HELP)
        tips.setObjectName("muted")
        tips.setWordWrap(True)
        lay.addWidget(tips)
        bar = QHBoxLayout()
        self.summary = QLabel(f"Tapez une recherche dans la barre du haut ({SEARCH_SHORTCUT}).")
        self.summary.setWordWrap(True)
        self.export_btn = QPushButton("Exporter les résultats (CSV)…")
        self.export_btn.clicked.connect(self._export)
        self.export_btn.setVisible(ctx.session.can("export.report"))
        self.export_btn.setEnabled(False)
        self.can_reveal = ctx.session.can("export.original")
        self.reveal_btn = QPushButton(REVEAL_LABEL)
        self.reveal_btn.setToolTip("Ouvre sur le disque le dossier de la vidéo du résultat sélectionné, avec le "
                                   "fichier mis en évidence (aussi par clic droit sur un résultat)")
        self.reveal_btn.clicked.connect(lambda: self._reveal())
        self.reveal_btn.setVisible(self.can_reveal)
        self.reveal_btn.setEnabled(False)
        bar.addWidget(self.summary, 1)
        bar.addWidget(self.reveal_btn)
        bar.addWidget(self.export_btn)
        lay.addLayout(bar)
        self.model = HitModel()
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setItemDelegateForColumn(3, HtmlDelegate(self.table))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(70)
        self.table.setWordWrap(True)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 120)
        self.table.setColumnWidth(1, 240)
        self.table.setColumnWidth(2, 120)
        self.table.doubleClicked.connect(self._open)
        self.table.activated.connect(self._open)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        lay.addWidget(self.table)

    def run(self, text: str, year: int | None = None, collection_id: int | None = None,
            collection_name: str | None = None):
        self.query = text.strip()
        self.filters = {"year": year, "collection_id": collection_id}
        if not self.query:
            return
        svc = SearchService(self.ctx.con, self.ctx.session)
        QApplication.setOverrideCursor(Qt.WaitCursor)        # 1re recherche visuelle : chargement du modèle
        try:
            hits = svc.search(self.query, year=year, collection_id=collection_id)
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            show_error(self, exc)
            return
        QApplication.restoreOverrideCursor()
        self.model.set_hits(hits)
        n_speech = sum(1 for h in hits if h.kind.startswith("parole"))
        n_videos = len({h.media_id for h in hits})
        n_image = sum(1 for h in hits if "image" in h.kind or h.kind == "personne")
        n_screen = sum(1 for h in hits if "texte" in h.kind)
        notes = ("\n" + " ".join(svc.notes)) if svc.notes else ""
        scope = " · ".join(x for x in (str(year) if year else "", collection_name or "") if x)
        scope = f" [{scope}]" if scope else ""
        self.summary.setText(f"{len(hits)} résultat(s){scope} dans {n_videos} vidéo(s) — "
                             f"{n_speech} passage(s) parlé(s), "
                             f"{n_screen} texte(s) à l'écran, {n_image} moment(s) à l'image. "
                             f"Entrée ou double-clic : ouvrir au timecode.{notes}")
        self.export_btn.setEnabled(bool(hits))
        self.reveal_btn.setEnabled(bool(hits))
        if hits:
            self.table.selectRow(0)
            self.table.setFocus()

    def _open(self, index):
        if not self.ctx.session.can("media.play"):
            show_error(self, "Votre rôle ne permet pas de lire les vidéos.")
            return
        h = self.model.hits[index.row()]
        self.open_media.emit(h.media_id, max(0, h.start_ms - 1000), self.query)

    def _menu(self, pos):
        index = self.table.indexAt(pos)
        if not index.isValid():
            return
        self.table.selectRow(index.row())
        menu = QMenu(self)
        if self.ctx.session.can("media.play"):
            menu.addAction("Ouvrir dans le lecteur au timecode", lambda: self._open(index))
        if self.can_reveal:
            menu.addAction(REVEAL_LABEL, lambda: self._reveal(index))
        if not menu.isEmpty():
            menu.exec(self.table.viewport().mapToGlobal(pos))

    def _reveal(self, index=None):
        """Ouvre sur le disque le dossier de la vidéo du résultat, avec le fichier sélectionné."""
        index = index if index is not None else self.table.currentIndex()
        if not index.isValid():
            return
        h = self.model.hits[index.row()]
        try:
            path = ExportService(self.ctx.con, self.ctx.session).reveal(h.media_id)
            reveal_in_folder(path)
        except Exception as exc:
            show_error(self, exc)

    def _export(self):
        dst, _ = QFileDialog.getSaveFileName(self, "Exporter les résultats", "resultats.csv", "CSV (*.csv)")
        if not dst:
            return
        try:
            ExportService(self.ctx.con, self.ctx.session).results_csv(self.query, self.model.hits, Path(dst))
        except Exception as exc:
            show_error(self, exc)

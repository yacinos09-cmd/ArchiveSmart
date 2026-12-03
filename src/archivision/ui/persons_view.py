"""Écran Personnalités : fiches, photos de référence, recherche des apparitions dans les vidéos."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListView, QListWidget,
                               QListWidgetItem, QMessageBox, QPushButton, QSplitter, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ..config import Settings
from ..services.person_service import PersonService
from .common import Worker, fmt_ms, set_primary, show_error
from .context import AppContext

HELP = ("Ajoutez 2 à 5 photos nettes de la personnalité (de face, éclairage différent si possible), puis lancez "
        "la recherche. Seules les vidéos analysées avec l'option « Détection des visages » sont parcourues. "
        "Vérifiez toujours les résultats : la reconnaissance faciale peut se tromper.")


class PersonsView(QWidget):
    open_media = Signal(int, int, str)

    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self.manage = ctx.session.can("faces.manage")
        self.person = None
        self.hits = []

        split = QSplitter()
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.addWidget(QLabel("Personnalités"))
        self.list = QListWidget()
        self.list.currentItemChanged.connect(self._load)
        ll.addWidget(self.list)
        row = QHBoxLayout()
        self.new_btn = QPushButton("Nouvelle…")
        self.new_btn.clicked.connect(self.new)
        self.del_btn = QPushButton("Supprimer")
        self.del_btn.clicked.connect(self.delete)
        for b in (self.new_btn, self.del_btn):
            b.setVisible(self.manage)
            row.addWidget(b)
        ll.addLayout(row)
        split.addWidget(left)

        right = QWidget()
        rl = QVBoxLayout(right)
        tip = QLabel(HELP)
        tip.setObjectName("muted")
        tip.setWordWrap(True)
        rl.addWidget(tip)
        form = QFormLayout()
        self.name, self.desc = QLineEdit(), QLineEdit()
        self.desc.setPlaceholderText("Fonction, période, remarques (ex. Ministre de la Santé 2016-2021)")
        for w in (self.name, self.desc):
            w.setReadOnly(not self.manage)
        form.addRow("Nom", self.name)
        form.addRow("Description", self.desc)
        rl.addLayout(form)
        self.save_btn = QPushButton("Enregistrer la fiche")
        self.save_btn.clicked.connect(self.save)
        self.save_btn.setVisible(self.manage)
        rl.addWidget(self.save_btn, alignment=Qt.AlignLeft)

        rl.addWidget(QLabel("Photos de référence"))
        self.photos = QListWidget()
        self.photos.setViewMode(QListView.IconMode)
        self.photos.setIconSize(QSize(96, 96))
        self.photos.setFixedHeight(130)
        self.photos.setResizeMode(QListView.Adjust)
        self.photos.setMovement(QListView.Static)
        rl.addWidget(self.photos)
        prow = QHBoxLayout()
        self.add_btn = set_primary(QPushButton("Ajouter des photos…"))
        self.add_btn.clicked.connect(self.add_photos)
        self.rm_btn = QPushButton("Retirer la photo")
        self.rm_btn.clicked.connect(self.remove_photo)
        for b in (self.add_btn, self.rm_btn):
            b.setVisible(self.manage)
            prow.addWidget(b)
        prow.addStretch(1)
        rl.addLayout(prow)

        srow = QHBoxLayout()
        self.search_btn = set_primary(QPushButton("Rechercher dans les vidéos"))
        self.search_btn.clicked.connect(self.search)
        self.threshold = QDoubleSpinBox()
        self.threshold.setRange(0.25, 0.90)
        self.threshold.setSingleStep(0.05)
        self.threshold.setDecimals(2)
        self.threshold.setValue(Settings.load().face_threshold)
        self.threshold.setToolTip("Ressemblance minimale (0,36 conseillé par OpenCV). Plus haut : moins de "
                                  "résultats mais plus sûrs.")
        self.summary = QLabel("")
        self.summary.setObjectName("muted")
        srow.addWidget(self.search_btn)
        srow.addWidget(QLabel("Seuil de ressemblance"))
        srow.addWidget(self.threshold)
        srow.addWidget(self.summary, 1)
        rl.addLayout(srow)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Visage", "Vidéo", "Timecode", "Ressemblance", "Images"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(76)
        self.table.setIconSize(QSize(72, 72))
        self.table.setColumnWidth(0, 90)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.doubleClicked.connect(self._open)
        rl.addWidget(self.table, 1)
        split.addWidget(right)
        split.setSizes([260, 900])
        QVBoxLayout(self).addWidget(split)
        self.refresh()

    def svc(self) -> PersonService:
        return PersonService(self.ctx.con, self.ctx.session)

    # ---------- Fiches ----------
    def refresh(self, select_id=None):
        self.list.blockSignals(True)
        self.list.clear()
        for p in self.svc().list_persons():
            it = QListWidgetItem(f"{p['name']}  ({p['n_photos']} photo{'s' if p['n_photos'] > 1 else ''})")
            it.setData(Qt.UserRole, p["id"])
            self.list.addItem(it)
            if p["id"] == select_id:
                self.list.setCurrentItem(it)
        self.list.blockSignals(False)
        if self.list.currentItem() is None and self.list.count():
            self.list.setCurrentRow(0)
        else:
            self._load(self.list.currentItem())

    def _load(self, item, *_):
        enabled = item is not None
        for w in (self.search_btn, self.add_btn, self.rm_btn, self.save_btn, self.del_btn):
            w.setEnabled(enabled)
        self.photos.clear()
        self.table.setRowCount(0)
        self.summary.setText("")
        if not enabled:
            self.person = None
            self.name.clear()
            self.desc.clear()
            return
        self.person = self.svc().get(item.data(Qt.UserRole))
        self.name.setText(self.person["name"])
        self.desc.setText(self.person["description"] or "")
        for ph in self.svc().photos(self.person["id"]):
            it = QListWidgetItem(QIcon(QPixmap(ph["path"]).scaled(96, 96, Qt.KeepAspectRatio,
                                                                   Qt.SmoothTransformation)), "")
            it.setData(Qt.UserRole, ph["id"])
            it.setToolTip(ph["added_at"])
            self.photos.addItem(it)

    def new(self):
        name, ok = QInputDialog.getText(self, "Nouvelle personnalité", "Nom (ex. « Ministre de la Santé ») :")
        if ok and name.strip():
            try:
                pid = self.svc().create(name)
            except Exception as exc:
                show_error(self, exc)
                return
            self.refresh(pid)
            self.add_photos()

    def save(self):
        if self.person:
            try:
                self.svc().update(self.person["id"], self.name.text(), self.desc.text())
            except Exception as exc:
                show_error(self, exc)
            self.refresh(self.person["id"])

    def delete(self):
        if self.person and QMessageBox.question(
                self, "Supprimer", f"Supprimer « {self.person['name']} » et ses photos de référence ?\n"
                "Les vidéos ne sont pas modifiées.") == QMessageBox.Yes:
            self.svc().delete(self.person["id"])
            self.refresh()

    # ---------- Photos ----------
    def add_photos(self):
        if not self.person:
            return
        files, _ = QFileDialog.getOpenFileNames(self, f"Photos de {self.person['name']}", "",
                                                "Images (*.jpg *.jpeg *.png *.bmp *.webp *.tif *.tiff)")
        if not files:
            return
        added, errors = 0, []
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for f in files:
                try:
                    self.svc().add_photo(self.person["id"], f)
                    added += 1
                except Exception as exc:
                    errors.append(str(exc))
        finally:
            QApplication.restoreOverrideCursor()
        if errors:
            QMessageBox.warning(self, "Photos", f"{added} photo(s) ajoutée(s).\n\n" + "\n".join(errors[:8]))
        self.refresh(self.person["id"])

    def remove_photo(self):
        it = self.photos.currentItem()
        if it is not None:
            self.svc().remove_photo(it.data(Qt.UserRole))
            self.refresh(self.person["id"])

    # ---------- Recherche ----------
    def search(self):
        if not self.person:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.hits = self.svc().search(self.person["id"], self.threshold.value())
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            show_error(self, exc)
            return
        QApplication.restoreOverrideCursor()
        n_videos = len({h.media_id for h in self.hits})
        self.summary.setText(f"{len(self.hits)} apparition(s) dans {n_videos} vidéo(s). Double-clic : ouvrir.")
        self.table.setRowCount(len(self.hits))
        for i, h in enumerate(self.hits):
            face = QTableWidgetItem("…")
            face.setData(Qt.UserRole, h.face_id)
            self.table.setItem(i, 0, face)
            extra = " · ".join(x for x in (h.project, h.shot_date) if x)
            self.table.setItem(i, 1, QTableWidgetItem(h.title + (f"\n{extra}" if extra else "")))
            self.table.setItem(i, 2, QTableWidgetItem(f"{fmt_ms(h.start_ms)} → {fmt_ms(h.end_ms, False)}"))
            self.table.setItem(i, 3, QTableWidgetItem(f"{h.score:.2f}"))
            self.table.setItem(i, 4, QTableWidgetItem(str(h.n_frames)))
        self._load_face_crops()

    def _load_face_crops(self):
        """Vignettes des visages trouvés, extraites en arrière-plan (30 premiers résultats)."""
        face_ids = [h.face_id for h in self.hits[:30]]

        def job(_worker):
            con = self.ctx.new_connection()
            try:
                svc = PersonService(con, self.ctx.session)
                return {fid: svc.face_crop(fid) for fid in face_ids}
            finally:
                con.close()

        def done(paths):
            for row in range(self.table.rowCount()):
                item = self.table.item(row, 0)
                p = paths.get(item.data(Qt.UserRole)) if item else None
                if p:
                    item.setText("")
                    item.setIcon(QIcon(str(p)))

        self._crops = Worker(job, self)
        self._crops.done.connect(done)
        self._crops.start()

    def _open(self, index):
        h = self.hits[index.row()]
        self.open_media.emit(h.media_id, max(0, h.start_ms - 1000), f'personne:"{self.person["name"]}"')

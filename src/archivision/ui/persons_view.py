"""Écran Personnalités : fiches (photos et voix de référence), recherche des apparitions, visages fréquents."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListView, QListWidget,
                               QListWidgetItem, QMessageBox, QPushButton, QSpinBox, QSplitter, QTableWidget,
                               QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from ..config import Settings
from ..services.person_service import PersonService
from .common import Worker, fmt_ms, set_primary, show_error
from .context import AppContext

HELP = ("Ajoutez 2 à 5 photos nettes de la personnalité (de face) et, si possible, un enregistrement de sa voix "
        "(10 s à 1 min où elle parle seule), puis lancez la recherche. Sont parcourues les vidéos analysées avec "
        "« Détection des visages » et/ou « Intervenants ». Vérifiez toujours les résultats : la reconnaissance "
        "peut se tromper.")
MEDIA_FILTER = ("Enregistrements (*.wav *.mp3 *.m4a *.aac *.flac *.ogg *.opus *.wma *.aif *.aiff *.mp4 *.mov *.mkv "
                "*.avi *.mxf *.mts *.mpg *.wmv);;Tous les fichiers (*)")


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

        rl.addWidget(QLabel("Voix de référence"))
        self.voices = QListWidget()
        self.voices.setFixedHeight(70)
        rl.addWidget(self.voices)
        vrow = QHBoxLayout()
        self.add_voice_btn = QPushButton("Ajouter un enregistrement de sa voix…")
        self.add_voice_btn.clicked.connect(self.add_voice)
        self.rm_voice_btn = QPushButton("Retirer la voix")
        self.rm_voice_btn.clicked.connect(self.remove_voice)
        for b in (self.add_voice_btn, self.rm_voice_btn):
            b.setVisible(self.manage)
            vrow.addWidget(b)
        vrow.addStretch(1)
        rl.addLayout(vrow)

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
        self.table.setHorizontalHeaderLabels(["Visage / voix", "Vidéo", "Timecode", "Ressemblance",
                                              "Images / passages"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(76)
        self.table.setIconSize(QSize(72, 72))
        self.table.setColumnWidth(0, 110)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        for col in (2, 3, 4):
            self.table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.table.doubleClicked.connect(self._open)
        rl.addWidget(self.table, 1)
        split.addWidget(right)
        split.setSizes([260, 900])
        self.tabs = QTabWidget()
        self.tabs.addTab(split, "Fiches")
        self.frequent = FrequentFacesView(ctx, self)
        self.tabs.addTab(self.frequent, "Visages fréquents")
        QVBoxLayout(self).addWidget(self.tabs)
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
        for w in (self.search_btn, self.add_btn, self.rm_btn, self.save_btn, self.del_btn, self.add_voice_btn,
                  self.rm_voice_btn):
            w.setEnabled(enabled)
        self.photos.clear()
        self.voices.clear()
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
        for v in self.svc().voices(self.person["id"]):
            it = QListWidgetItem(f"🎙  {v['label']}")
            it.setData(Qt.UserRole, v["id"])
            it.setToolTip(v["added_at"])
            self.voices.addItem(it)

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

    # ---------- Voix ----------
    def add_voice(self):
        if not self.person:
            return
        path, _ = QFileDialog.getOpenFileName(self, f"Voix de {self.person['name']}", "", MEDIA_FILTER)
        if not path:
            return
        start, ok = QInputDialog.getInt(self, "Échantillon de voix",
                                        "À partir de quelle seconde parle-t-elle seule ? (1 minute est utilisée)",
                                        0, 0, 36000)
        if not ok:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.svc().add_voice_file(self.person["id"], path, start_s=start)
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            show_error(self, exc)
            return
        QApplication.restoreOverrideCursor()
        self.refresh(self.person["id"])

    def remove_voice(self):
        it = self.voices.currentItem()
        if it is not None:
            self.svc().remove_voice(it.data(Qt.UserRole))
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
            face = QTableWidgetItem("…" if h.face_id else "🎙 voix")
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
        face_ids = [h.face_id for h in self.hits if h.face_id][:30]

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
                p = paths.get(item.data(Qt.UserRole)) if item and item.data(Qt.UserRole) else None
                if p:
                    item.setText("")
                    item.setIcon(QIcon(str(p)))

        self._crops = Worker(job, self)
        self._crops.done.connect(done)
        self._crops.start()

    def _open(self, index):
        h = self.hits[index.row()]
        self.open_media.emit(h.media_id, max(0, h.start_ms - 1000), f'personne:"{self.person["name"]}"')


class FrequentFacesView(QWidget):
    """Visages qui reviennent souvent dans la bibliothèque sans correspondre à une personnalité connue."""

    def __init__(self, ctx: AppContext, persons: PersonsView):
        super().__init__()
        self.ctx = ctx
        self.persons = persons
        self.manage = ctx.session.can("faces.manage")
        self.clusters = []
        lay = QVBoxLayout(self)
        tip = QLabel("Regroupe les visages nets qui reviennent dans les vidéos analysées (« Détection des visages ») "
                     "et ne correspondent à aucune personnalité. Cliquez sur un visage pour voir la liste des vidéos "
                     "où il apparaît. Nommez un groupe pour créer la fiche et retrouver toutes ses apparitions, ou "
                     "ignorez-le (figurant, public…).")
        tip.setObjectName("muted")
        tip.setWordWrap(True)
        lay.addWidget(tip)
        row = QHBoxLayout()
        self.min_faces = QSpinBox()
        self.min_faces.setRange(2, 500)
        self.min_faces.setValue(4)
        self.min_faces.setToolTip("Nombre minimal d'images où le visage apparaît")
        self.run_btn = set_primary(QPushButton("Chercher les visages fréquents"))
        self.run_btn.clicked.connect(self.discover)
        self.status = QLabel("")
        self.status.setObjectName("muted")
        row.addWidget(QLabel("Apparitions minimum"))
        row.addWidget(self.min_faces)
        row.addWidget(self.run_btn)
        row.addWidget(self.status, 1)
        for w in (self.min_faces, self.run_btn):
            w.setVisible(self.manage)
        lay.addLayout(row)
        self.grid = QListWidget()
        self.grid.setViewMode(QListView.IconMode)
        self.grid.setIconSize(QSize(112, 112))
        self.grid.setResizeMode(QListView.Adjust)
        self.grid.setMovement(QListView.Static)
        self.grid.setSpacing(10)
        self.grid.setWordWrap(True)
        self.grid.itemDoubleClicked.connect(lambda _it: self.open_first())
        self.grid.currentItemChanged.connect(self._show_videos)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        self.videos_lbl = QLabel("Cliquez sur un visage pour voir les vidéos où il apparaît.")
        self.videos_lbl.setObjectName("muted")
        self.videos_lbl.setWordWrap(True)
        rl.addWidget(self.videos_lbl)
        self.videos = QTableWidget(0, 5)
        self.videos.setHorizontalHeaderLabels(["", "Vidéo", "Date", "Apparitions", "Première → dernière"])
        self.videos.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.videos.setSelectionMode(QAbstractItemView.SingleSelection)
        self.videos.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.videos.verticalHeader().setVisible(False)
        self.videos.verticalHeader().setDefaultSectionSize(60)
        self.videos.setIconSize(QSize(54, 54))
        self.videos.setColumnWidth(0, 64)
        self.videos.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        for col in (2, 3, 4):
            self.videos.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.videos.setToolTip("Double-clic : ouvrir la vidéo à la première apparition de ce visage")
        self.videos.doubleClicked.connect(self._open_video)
        rl.addWidget(self.videos, 1)
        self.video_rows = []
        split = QSplitter()
        split.addWidget(self.grid)
        split.addWidget(right)
        split.setSizes([520, 560])
        lay.addWidget(split, 1)
        brow = QHBoxLayout()
        self.name_btn = set_primary(QPushButton("Nommer…"))
        self.name_btn.clicked.connect(self.name)
        self.ignore_btn = QPushButton("Ignorer")
        self.ignore_btn.clicked.connect(self.ignore)
        self.open_btn = QPushButton("Voir la première apparition")
        self.open_btn.clicked.connect(self.open_first)
        for b in (self.name_btn, self.ignore_btn):
            b.setVisible(self.manage)
            brow.addWidget(b)
        brow.addWidget(self.open_btn)
        brow.addStretch(1)
        lay.addLayout(brow)
        self.reload()

    def svc(self):
        from ..services.face_cluster_service import FaceClusterService

        return FaceClusterService(self.ctx.con, self.ctx.session)

    def reload(self):
        self.clusters = self.svc().list_clusters()
        self.grid.clear()
        self._show_videos(None)
        for c in self.clusters:
            it = QListWidgetItem(f"{c.n_videos} vidéo(s)\n{c.n_faces} image(s)")
            it.setData(Qt.UserRole, c.id)
            it.setToolTip("Double-clic : voir la première apparition")
            self.grid.addItem(it)
        self.status.setText(f"{len(self.clusters)} visage(s) fréquent(s) non identifié(s)." if self.clusters else "")
        self._load_crops()

    def _load_crops(self):
        from ..services.person_service import PersonService

        wanted = {c.id: c.face_ids[0] for c in self.clusters if c.face_ids}

        def job(_worker):
            con = self.ctx.new_connection()
            try:
                ps = PersonService(con, self.ctx.session)
                return {cid: ps.face_crop(fid) for cid, fid in wanted.items()}
            finally:
                con.close()

        def done(paths):
            for i in range(self.grid.count()):
                it = self.grid.item(i)
                p = paths.get(it.data(Qt.UserRole))
                if p:
                    it.setIcon(QIcon(str(p)))

        self._crops = Worker(job, self)
        self._crops.done.connect(done)
        self._crops.start()

    def discover(self):
        self.run_btn.setEnabled(False)
        self.status.setText("Recherche en cours…")
        min_faces = self.min_faces.value()

        def job(_worker):
            con = self.ctx.new_connection()
            try:
                from ..services.face_cluster_service import FaceClusterService

                return len(FaceClusterService(con, self.ctx.session).discover(min_faces=min_faces))
            finally:
                con.close()

        def done(_n):
            self.run_btn.setEnabled(True)
            self.reload()
            if not self.clusters:
                self.status.setText("Aucun visage fréquent non identifié (ou aucune vidéo analysée avec "
                                    "« Détection des visages »).")

        def failed(exc):
            self.run_btn.setEnabled(True)
            self.status.setText("")
            show_error(self, exc)

        self._job = Worker(job, self)
        self._job.done.connect(done)
        self._job.failed.connect(failed)
        self._job.start()

    def _show_videos(self, item, *_):
        """Liste des vidéos où apparaît le visage sélectionné."""
        self.videos.setRowCount(0)
        self.video_rows = []
        c = next((c for c in self.clusters if item is not None and c.id == item.data(Qt.UserRole)), None)
        if c is None:
            self.videos_lbl.setText("Cliquez sur un visage pour voir les vidéos où il apparaît.")
            return
        try:
            self.video_rows = self.svc().videos(c.id)
        except Exception as exc:
            show_error(self, exc)
            return
        n = len(self.video_rows)
        self.videos_lbl.setText(f"Ce visage apparaît dans {n} vidéo(s). Double-clic : ouvrir à sa première "
                                "apparition.")
        self.videos.setRowCount(n)
        for i, r in enumerate(self.video_rows):
            self.videos.setItem(i, 0, QTableWidgetItem(""))
            extra = f"\n{r['collection_name']}" if r["collection_name"] else ""
            self.videos.setItem(i, 1, QTableWidgetItem(r["title"] + extra))
            self.videos.item(i, 1).setToolTip(r["file_name"])
            self.videos.setItem(i, 2, QTableWidgetItem(r["shot_date"] or "—"))
            self.videos.setItem(i, 3, QTableWidgetItem(f"{r['n_faces']} image(s)"))
            span = f"{fmt_ms(r['first_ts'], False)}" + (f" → {fmt_ms(r['last_ts'], False)}"
                                                       if r["last_ts"] != r["first_ts"] else "")
            self.videos.setItem(i, 4, QTableWidgetItem(span))
        self._load_video_crops([r["best_face"] for r in self.video_rows[:40]])

    def _load_video_crops(self, face_ids):
        rows = list(self.video_rows)

        def job(_worker):
            con = self.ctx.new_connection()
            try:
                ps = PersonService(con, self.ctx.session)
                return {fid: ps.face_crop(fid) for fid in face_ids if fid}
            finally:
                con.close()

        def done(paths):
            if rows != self.video_rows:                        # un autre visage a été sélectionné entre-temps
                return
            for i, r in enumerate(rows):
                p = paths.get(r["best_face"])
                if p and self.videos.item(i, 0):
                    self.videos.item(i, 0).setIcon(QIcon(str(p)))

        self._vcrops = Worker(job, self)
        self._vcrops.done.connect(done)
        self._vcrops.start()

    def _open_video(self, index):
        if 0 <= index.row() < len(self.video_rows):
            r = self.video_rows[index.row()]
            self.persons.open_media.emit(r["media_id"], max(0, r["first_ts"] - 1000), "")

    def _current(self):
        it = self.grid.currentItem()
        return next((c for c in self.clusters if it and c.id == it.data(Qt.UserRole)), None)

    def name(self):
        c = self._current()
        if c is None:
            return
        ps = PersonService(self.ctx.con, self.ctx.session)
        persons = ps.list_persons()
        new_label = "➕ Nouvelle personnalité…"
        choice, ok = QInputDialog.getItem(self, "Nommer ce visage",
                                          f"Visage vu dans {c.n_videos} vidéo(s). Qui est-ce ?",
                                          [new_label] + [p["name"] for p in persons], 0, False)
        if not ok:
            return
        try:
            if choice == new_label:
                name, ok = QInputDialog.getText(self, "Nouvelle personnalité", "Nom :")
                if not ok or not name.strip():
                    return
                QApplication.setOverrideCursor(Qt.WaitCursor)
                pid = self.svc().name_cluster(c.id, new_name=name)
            else:
                QApplication.setOverrideCursor(Qt.WaitCursor)
                pid = self.svc().name_cluster(c.id, person_id=next(p["id"] for p in persons if p["name"] == choice))
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            show_error(self, exc)
            return
        QApplication.restoreOverrideCursor()
        self.reload()
        self.persons.refresh(pid)
        self.persons.tabs.setCurrentIndex(0)
        self.persons.search()

    def ignore(self):
        c = self._current()
        if c is not None:
            self.svc().ignore_cluster(c.id)
            self.reload()

    def open_first(self):
        c = self._current()
        if c is not None and c.first_media is not None:
            self.persons.open_media.emit(c.first_media, max(0, c.first_ts - 1000), "")

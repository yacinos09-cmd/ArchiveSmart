"""Écran Bibliothèque : liste des vidéos, import, inspecteur de métadonnées."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QMessageBox, QPlainTextEdit, QProgressDialog, QPushButton, QSplitter, QTableView,
                               QTableWidget, QTableWidgetItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ..config import Settings
from ..indexing import jobs as jobq
from ..services.library_service import MONTHS, NO_COLLECTION, UNKNOWN, LibraryService
from .common import STATUS_LABELS, Worker, fmt_ms, set_primary, show_error, thumb
from .context import AppContext

COLUMNS = [("", None), ("Titre", "title"), ("Durée", "duration_ms"), ("Date", "shot_date"),
           ("Projet", "project"), ("Lieu", "location"), ("Collection", "collection_name"), ("État", "status")]


def _key(item: QTreeWidgetItem) -> tuple:
    """(collection, année, mois) d'un nœud du classement (Qt peut rendre une liste au lieu d'un tuple)."""
    data = item.data(0, Qt.UserRole)
    return tuple(data) if data is not None else (None, None, None)


class MediaModel(QAbstractTableModel):
    def __init__(self):
        super().__init__()
        self.rows: list = []

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = list(rows)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return COLUMNS[section][0]
        return None

    def data(self, index, role=Qt.DisplayRole):
        r = self.rows[index.row()]
        key = COLUMNS[index.column()][1]
        if role == Qt.DecorationRole and index.column() == 0:
            return thumb(r["thumb"], 96)
        if role == Qt.DisplayRole and key:
            v = r[key]
            if key == "duration_ms":
                return fmt_ms(v, False) if v else ""
            if key == "status":
                return STATUS_LABELS.get(v, v)
            if key == "title":
                return v or r["file_name"]
            return v or ""
        if role == Qt.ToolTipRole:
            return r["file_name"]
        if role == Qt.UserRole:
            return r["id"]
        return None


class ImportDialog(QDialog):
    def __init__(self, collections, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Importer des vidéos")
        self.setMinimumWidth(520)
        self.files: list[Path] = []
        self.folder: Path | None = None
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        b_dir = QPushButton("Choisir un dossier ou un disque…")
        b_net = QPushButton("Disque réseau (adresse IP)…")
        b_net.setToolTip("NAS ou dossier partagé d'un serveur : \\\\192.168.1.20\\Archives")
        b_files = QPushButton("Choisir des fichiers…")
        b_dir.clicked.connect(self._pick_dir)
        b_net.clicked.connect(self._pick_network)
        b_files.clicked.connect(self._pick_files)
        row.addWidget(b_dir)
        row.addWidget(b_net)
        row.addWidget(b_files)
        lay.addLayout(row)
        self.summary = QLabel("Aucun fichier sélectionné.")
        self.summary.setObjectName("muted")
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)
        self.watch = QCheckBox("Suivre ce dossier : à chaque ouverture, signaler les nouvelles vidéos et proposer de "
                               "les indexer")
        self.watch.setChecked(True)
        self.watch.setEnabled(False)
        lay.addWidget(self.watch)
        form = QFormLayout()
        self.collection = QComboBox()
        self.collection.addItem("(aucune)", None)
        for c in collections:
            self.collection.addItem(c["name"], c["id"])
        self.project, self.location, self.date = QLineEdit(), QLineEdit(), QLineEdit()
        self.date.setPlaceholderText("AAAA-MM-JJ (sinon lue dans le fichier)")
        form.addRow("Collection", self.collection)
        form.addRow("Projet", self.project)
        form.addRow("Lieu", self.location)
        form.addRow("Date de tournage", self.date)
        lay.addLayout(form)
        self.visual = VisualOptions(Settings.load())
        lay.addWidget(self.visual)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        set_primary(btns.button(QDialogButtonBox.Ok)).setText("Importer et indexer")
        btns.accepted.connect(self._ok)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _pick_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Dossier à importer (sous-dossiers inclus)")
        if d:
            self._use_folder(Path(d))

    def _pick_network(self):
        dlg = NetworkDialog(self)
        if dlg.exec() == QDialog.Accepted and dlg.path is not None:
            self._use_folder(dlg.path)

    def _use_folder(self, folder: Path):
        QApplication.setOverrideCursor(Qt.WaitCursor)       # un partage réseau peut être long à parcourir
        try:
            self.files = LibraryService.scan(folder)
        except OSError as exc:
            QApplication.restoreOverrideCursor()
            show_error(self, f"Lecture du dossier impossible : {exc}")
            return
        QApplication.restoreOverrideCursor()
        self.folder = folder
        self.watch.setEnabled(True)
        self.summary.setText(f"{len(self.files)} vidéo(s) trouvée(s) dans {folder}")

    def _pick_files(self):
        fs, _ = QFileDialog.getOpenFileNames(
            self, "Vidéos à importer", "",
            "Vidéos (*.mp4 *.m4v *.mov *.mkv *.avi *.mxf *.mts *.m2ts *.ts *.mpg *.mpeg *.wmv *.webm *.dv);;"
            "Tous les fichiers (*)")
        if fs:
            self.files = [Path(f) for f in fs]
            self.folder = None
            self.watch.setEnabled(False)
            self.summary.setText(f"{len(self.files)} fichier(s) sélectionné(s)")

    def _ok(self):
        if not self.files:
            show_error(self, "Sélectionnez au moins un dossier ou un fichier.")
            return
        self.accept()

    def meta(self) -> dict:
        return {"project": self.project.text().strip(), "location": self.location.text().strip(),
                "shot_date": self.date.text().strip()}


class NetworkDialog(QDialog):
    """Connexion à un disque réseau (NAS, dossier partagé d'un serveur) par son adresse IP ou son nom."""

    def __init__(self, parent=None):
        super().__init__(parent)
        import sys

        self.setWindowTitle("Disque réseau")
        self.setMinimumWidth(520)
        self.path: Path | None = None
        lay = QVBoxLayout(self)
        tip = QLabel("Adresse du dossier partagé, par exemple <b>\\\\192.168.1.20\\Archives</b> ou "
                     "<b>smb://192.168.1.20/Archives/JT</b>. Laissez l'utilisateur vide si le partage est ouvert "
                     "ou déjà connecté.")
        tip.setWordWrap(True)
        tip.setObjectName("muted")
        lay.addWidget(tip)
        form = QFormLayout()
        self.address = QLineEdit()
        self.address.setPlaceholderText("\\\\192.168.1.20\\Archives")
        self.user = QLineEdit()
        self.user.setPlaceholderText("utilisateur ou DOMAINE\\utilisateur")
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        form.addRow("Adresse", self.address)
        form.addRow("Utilisateur", self.user)
        form.addRow("Mot de passe", self.password)
        lay.addLayout(form)
        self.remember = QCheckBox("Mémoriser le mot de passe sur cet ordinateur (reconnexion automatique)")
        self.remember.setChecked(True)
        self.remember.setVisible(sys.platform == "win32")
        lay.addWidget(self.remember)
        if sys.platform == "darwin":
            note = QLabel("Si le partage est déconnecté plus tard, macOS redemandera le mot de passe "
                          "(cochez alors « Mémoriser ce mot de passe dans mon trousseau »).")
            note.setWordWrap(True)
            note.setObjectName("muted")
            lay.addWidget(note)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        self.btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        set_primary(self.btns.button(QDialogButtonBox.Ok)).setText("Se connecter")
        self.btns.accepted.connect(self._connect)
        self.btns.rejected.connect(self.reject)
        lay.addWidget(self.btns)

    def _connect(self):
        from ..infra import network

        try:
            ns = network.parse_address(self.address.text())
        except network.NetworkError as exc:
            self.status.setText(f"<span style='color:#e06c6c'>{exc}</span>")
            return
        user, password, remember = self.user.text(), self.password.text(), self.remember.isChecked()
        self.btns.setEnabled(False)
        self.status.setText(f"Connexion à {ns.host}…")

        def job(_worker):
            if not network.reachable(ns.host, timeout=4):
                raise network.NetworkError(f"Aucune réponse de {ns.host} : vérifiez l'adresse IP, que le serveur "
                                           "est allumé et que cet ordinateur est sur le même réseau.")
            return network.connect(ns, user, password, remember)

        def done(path):
            self.path = path
            self.accept()

        def failed(exc):
            self.btns.setEnabled(True)
            self.status.setText(f"<span style='color:#e06c6c'>{exc}</span>")

        self._job = Worker(job, self)
        self._job.done.connect(done)
        self._job.failed.connect(failed)
        self._job.start()


class NewVideosDialog(QDialog):
    """Nouvelles vidéos trouvées dans les dossiers suivis : importer et indexer, ignorer, ou plus tard."""
    IMPORT, IGNORE = 1, 2

    def __init__(self, result, folders: dict, parent=None):
        super().__init__(parent)
        from ..services.watch_service import human_size

        self.setWindowTitle("Nouvelles vidéos")
        self.resize(760, 520)
        self.action = 0
        lay = QVBoxLayout(self)
        n, nf = len(result.new), len(result.by_folder())
        head = QLabel(f"<b>{n} nouvelle(s) vidéo(s)</b> ont été ajoutées dans {nf} dossier(s) suivi(s) depuis la "
                      "dernière ouverture. Voulez-vous les importer et les indexer ?")
        head.setWordWrap(True)
        lay.addWidget(head)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Vidéo", "Taille"])
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.items: list[tuple[QTreeWidgetItem, object]] = []
        for fid, vids in result.by_folder().items():
            w = folders.get(fid)
            label = w["display_path"] if w else "?"
            if w and w["collection_name"]:
                label += f"   → collection « {w['collection_name']} »"
            top = QTreeWidgetItem([f"{label}  ({len(vids)})", ""])
            top.setToolTip(0, label)
            top.setFlags(top.flags() | Qt.ItemIsAutoTristate | Qt.ItemIsUserCheckable)
            self.tree.addTopLevelItem(top)
            for v in sorted(vids, key=lambda v: v.rel_path.lower()):
                it = QTreeWidgetItem([v.label or v.path.name, human_size(v.size)])
                it.setToolTip(0, str(v.path))
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(0, Qt.Checked)
                top.addChild(it)
                self.items.append((it, v))
            top.setExpanded(len(result.new) <= 60)
        lay.addWidget(self.tree, 1)
        if result.unreachable:
            warn = QLabel("Dossiers non vérifiés (disque débranché ou réseau indisponible) : "
                          + ", ".join(result.unreachable))
            warn.setWordWrap(True)
            warn.setObjectName("muted")
            lay.addWidget(warn)
        note = QLabel("Les vidéos importées reprennent la collection, le projet, le lieu et les analyses choisis "
                      "lors du premier import du dossier. « Ignorer » ne les proposera plus (elles restent sur le "
                      "disque et peuvent toujours être importées à la main).")
        note.setWordWrap(True)
        note.setObjectName("muted")
        lay.addWidget(note)
        row = QHBoxLayout()
        imp = set_primary(QPushButton("Importer et indexer la sélection"))
        imp.clicked.connect(lambda: self._done(self.IMPORT))
        ign = QPushButton("Ignorer la sélection")
        ign.clicked.connect(lambda: self._done(self.IGNORE))
        later = QPushButton("Plus tard")
        later.clicked.connect(self.reject)
        row.addWidget(imp)
        row.addWidget(ign)
        row.addStretch(1)
        row.addWidget(later)
        lay.addLayout(row)

    def selected(self) -> list:
        return [v for it, v in self.items if it.checkState(0) == Qt.Checked]

    def _done(self, action):
        if not self.selected():
            show_error(self, "Cochez au moins une vidéo.")
            return
        self.action = action
        self.accept()


class WatchedFoldersDialog(QDialog):
    """Dossiers suivis : liste, vérification immédiate, arrêt du suivi."""

    def __init__(self, library: "LibraryView"):
        super().__init__(library)
        self.library = library
        self.setWindowTitle("Dossiers suivis")
        self.resize(780, 380)
        lay = QVBoxLayout(self)
        tip = QLabel("À chaque ouverture d'ArchiVision, ces dossiers sont revérifiés et les nouvelles vidéos vous "
                     "sont proposées. Un dossier est suivi quand vous l'importez avec la case « Suivre ce dossier ».")
        tip.setWordWrap(True)
        tip.setObjectName("muted")
        lay.addWidget(tip)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Dossier", "Collection", "Dernière vérification (UTC)"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        check = set_primary(QPushButton("Vérifier maintenant"))
        check.clicked.connect(self._check)
        rm = QPushButton("Ne plus suivre ce dossier")
        rm.clicked.connect(self._remove)
        close = QPushButton("Fermer")
        close.clicked.connect(self.accept)
        row.addWidget(check)
        row.addWidget(rm)
        row.addStretch(1)
        row.addWidget(close)
        lay.addLayout(row)
        self.refresh()

    def svc(self):
        from ..services.watch_service import WatchService

        return WatchService(self.library.ctx.con, self.library.ctx.session)

    def refresh(self):
        self.rows = self.svc().list_folders()
        self.table.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            for j, v in enumerate((r["display_path"], r["collection_name"] or "—", r["last_scan"] or "—")):
                self.table.setItem(i, j, QTableWidgetItem(v))

    def _remove(self):
        r = self.table.currentRow()
        if 0 <= r < len(self.rows) and QMessageBox.question(
                self, "Dossiers suivis", f"Ne plus suivre « {self.rows[r]['display_path']} » ?\n"
                "Les vidéos déjà importées restent dans la bibliothèque.") == QMessageBox.Yes:
            self.svc().remove(self.rows[r]["id"])
            self.refresh()

    def _check(self):
        self.library.check_new_videos(startup=False, after=self.refresh)


class VisualOptions(QGroupBox):
    """Analyses optionnelles cochables (phases 2 et 3)."""

    def __init__(self, settings: Settings, title: str = "Analyses optionnelles (plus longues)"):
        super().__init__(title)
        lay = QVBoxLayout(self)
        self.scenes = QCheckBox("Analyse visuelle : rechercher ce qu'on voit (objets, lieux, scènes)")
        self.faces = QCheckBox("Détection des visages : rechercher des personnalités")
        self.ocr = QCheckBox("Texte à l'écran : lire les bandeaux, titres et panneaux")
        self.voices = QCheckBox("Intervenants : distinguer qui parle et reconnaître les voix")
        self.scenes.setChecked(settings.analyze_scenes_default)
        self.faces.setChecked(settings.analyze_faces_default)
        self.ocr.setChecked(settings.analyze_ocr_default)
        self.voices.setChecked(settings.analyze_voices_default)
        note = QLabel(f"Une image analysée toutes les {settings.frame_every_s} s (texte : toutes les "
                      f"{max(settings.frame_every_s, settings.ocr_every_s)} s). Le modèle visuel (~400 Mo) est "
                      "téléchargé au premier usage ; visages, texte et voix fonctionnent hors ligne.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        for w in (self.scenes, self.faces, self.ocr, self.voices, note):
            lay.addWidget(w)

    def any_checked(self) -> bool:
        return any(c.isChecked() for c in (self.scenes, self.faces, self.ocr, self.voices))


class VisualDialog(QDialog):
    def __init__(self, n: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Analyses optionnelles")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Lancer des analyses sur {n} vidéo(s) sélectionnée(s) :"))
        self.options = VisualOptions(Settings.load(), "Analyses à effectuer")
        self.options.scenes.setChecked(True)
        lay.addWidget(self.options)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        set_primary(btns.button(QDialogButtonBox.Ok)).setText("Lancer l'analyse")
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)


class Inspector(QWidget):
    saved = Signal()

    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self.media_id = None
        lay = QVBoxLayout(self)
        self.header = QLabel("Sélectionnez une vidéo")
        self.header.setObjectName("h1")
        self.header.setWordWrap(True)
        lay.addWidget(self.header)
        self.tech = QLabel("")
        self.tech.setObjectName("muted")
        self.tech.setWordWrap(True)
        self.tech.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.tech)
        form = QFormLayout()
        self.title, self.date, self.location, self.project, self.tags = (QLineEdit() for _ in range(5))
        self.tags.setPlaceholderText("séparés par des virgules")
        self.collection = QComboBox()
        self.sensitive = QCheckBox("Contenu sensible")
        self.notes = QPlainTextEdit()
        self.notes.setFixedHeight(90)
        form.addRow("Titre", self.title)
        form.addRow("Date", self.date)
        form.addRow("Lieu", self.location)
        form.addRow("Projet", self.project)
        form.addRow("Collection", self.collection)
        form.addRow("Tags", self.tags)
        form.addRow("Notes", self.notes)
        form.addRow("", self.sensitive)
        lay.addLayout(form)
        self.save_btn = set_primary(QPushButton("Enregistrer"))
        self.save_btn.clicked.connect(self._save)
        lay.addWidget(self.save_btn)
        lay.addStretch(1)
        self.setEnabled(False)

    def load(self, media_id: int | None):
        self.media_id = media_id
        if media_id is None:
            self.setEnabled(False)
            return
        lib = LibraryService(self.ctx.con, self.ctx.session)
        m = lib.get_media(media_id)
        self.setEnabled(True)
        self.header.setText(m["title"] or m["file_name"])
        path = lib.media_path(media_id) if self.ctx.session.can("media.play") else None
        res = f"{m['width']}×{m['height']}" if m["width"] else "audio seul"
        self.tech.setText(
            f"{m['file_name']} · {fmt_ms(m['duration_ms'], False)} · {res} · {m['video_codec'] or '?'} / "
            f"{m['audio_codec'] or '?'} · {m['fps'] or '?'} i/s"
            + (f" · TC {m['start_tc']}" if m["start_tc"] else "")
            + f"\n{path if path else 'Fichier hors ligne (disque débranché ?)'}"
            + f"\nLangue : {m['language'] or '—'} · État : {STATUS_LABELS.get(m['status'], m['status'])}")
        self.title.setText(m["title"] or "")
        self.date.setText(m["shot_date"] or "")
        self.location.setText(m["location"] or "")
        self.project.setText(m["project"] or "")
        self.notes.setPlainText(m["notes"] or "")
        self.sensitive.setChecked(bool(m["sensitive"]))
        self.sensitive.setVisible(self.ctx.session.can("media.view_sensitive"))
        self.tags.setText(", ".join(lib.tags(media_id)))
        self.collection.clear()
        self.collection.addItem("(aucune)", None)
        for c in lib.collections():
            self.collection.addItem(c["name"], c["id"])
        self.collection.setCurrentIndex(max(0, self.collection.findData(m["collection_id"])))
        from ..services.authorization import can_write_media
        writable = can_write_media(self.ctx.con, self.ctx.session, media_id)
        for w in (self.title, self.date, self.location, self.project, self.tags, self.notes):
            w.setReadOnly(not writable)
        self.collection.setEnabled(writable)
        self.sensitive.setEnabled(writable)
        self.save_btn.setVisible(writable)

    def _save(self):
        lib = LibraryService(self.ctx.con, self.ctx.session)
        try:
            lib.update_metadata(self.media_id, {
                "title": self.title.text().strip() or None, "shot_date": self.date.text().strip() or None,
                "location": self.location.text().strip() or None, "project": self.project.text().strip() or None,
                "notes": self.notes.toPlainText().strip() or None, "collection_id": self.collection.currentData(),
                "sensitive": int(self.sensitive.isChecked())})
            lib.set_tags(self.media_id, self.tags.text().split(","))
        except Exception as exc:
            show_error(self, exc)
            return
        self.saved.emit()


class LibraryView(QWidget):
    open_media = Signal(int, int, str)   # media_id, position ms, requête (marqueurs)

    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        lay = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.import_btn = set_primary(QPushButton("Importer…"))
        self.import_btn.clicked.connect(self._import)
        self.import_btn.setVisible(ctx.session.can("library.import"))
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filtrer par titre, fichier, projet, lieu, notes…")
        self.filter.textChanged.connect(lambda *_: self._load_rows())
        self.status = QComboBox()
        self.status.addItem("Tous les états", None)
        for k, v in STATUS_LABELS.items():
            self.status.addItem(v, k)
        self.status.currentIndexChanged.connect(lambda *_: self._load_rows())
        self.count = QLabel("")
        self.count.setObjectName("muted")
        self.watch_btn = QPushButton("Dossiers suivis…")
        self.watch_btn.setToolTip("Dossiers revérifiés à chaque ouverture pour signaler les nouvelles vidéos")
        self.watch_btn.clicked.connect(lambda: WatchedFoldersDialog(self).exec())
        self.watch_btn.setVisible(ctx.session.can("library.import"))
        for w in (self.import_btn, self.watch_btn, self.filter, self.status, self.count):
            bar.addWidget(w)
        bar.setStretch(2, 1)
        lay.addLayout(bar)

        split = QSplitter()
        # Classement : collection -> année de tournage -> mois
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Classement", "Vidéos"])
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.tree.setToolTip("Collections, puis années et mois de tournage")
        self.tree.currentItemChanged.connect(lambda *_: self._load_rows())
        split.addWidget(self.tree)
        self._node: tuple = (None, None, None)          # (collection, année, mois) sélectionnés
        self.model = MediaModel()
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(60)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.setColumnWidth(0, 104)
        self.table.setSortingEnabled(False)
        self.table.doubleClicked.connect(self._open)
        self.table.selectionModel().selectionChanged.connect(self._selected)
        self.table.setContextMenuPolicy(Qt.ActionsContextMenu)
        self._add_actions()
        split.addWidget(self.table)
        self.inspector = Inspector(ctx)
        self.inspector.saved.connect(self.refresh)
        split.addWidget(self.inspector)
        split.setSizes([250, 820, 340])
        lay.addWidget(split, 1)
        self.reload_collections()

    def _add_actions(self):
        from PySide6.QtGui import QAction
        s = self.ctx.session
        acts = [("Ouvrir dans le lecteur", self._open, s.can("media.play")),
                ("Analyses optionnelles (images, visages, texte, voix)…", self._visual, s.can("jobs.manage")),
                ("Indexer en priorité", self._urgent, s.can("jobs.manage")),
                ("Réindexer", self._reindex, s.can("jobs.manage")),
                ("Retirer de la bibliothèque", self._remove, s.can("library.delete"))]
        for label, fn, ok in acts:
            if ok:
                a = QAction(label, self.table)
                a.triggered.connect(lambda _=False, f=fn: f())
                self.table.addAction(a)

    def reload_collections(self):
        self.refresh()

    # ---------- Classement collection / année / mois ----------
    def _fill_tree(self):
        """Reconstruit l'arbre en gardant la sélection et les branches ouvertes."""
        expanded = set()
        it = self.tree.invisibleRootItem()
        stack = [it.child(i) for i in range(it.childCount())]
        while stack:
            node = stack.pop()
            if node.isExpanded():
                expanded.add(_key(node))
            stack += [node.child(i) for i in range(node.childCount())]
        current = self._node
        tree = LibraryService(self.ctx.con, self.ctx.session).tree()
        self.tree.blockSignals(True)
        self.tree.clear()
        total = sum(c["n"] for c in tree)
        root = QTreeWidgetItem(["Toutes les vidéos", str(total)])
        root.setData(0, Qt.UserRole, (None, None, None))
        self.tree.addTopLevelItem(root)
        select = root
        for c in tree:
            ci = QTreeWidgetItem([c["name"], str(c["n"])])
            ci.setData(0, Qt.UserRole, (c["id"], None, None))
            ci.setToolTip(0, "Vidéos sans collection" if c["id"] == NO_COLLECTION else f"Collection « {c['name']} »")
            self.tree.addTopLevelItem(ci)
            for y in c["years"]:
                ykey = y["year"] if y["year"] is not None else UNKNOWN
                yi = QTreeWidgetItem([str(y["year"]) if y["year"] is not None else "Date inconnue", str(y["n"])])
                yi.setData(0, Qt.UserRole, (c["id"], ykey, None))
                ci.addChild(yi)
                if y["year"] is None:
                    continue
                for m in y["months"]:
                    mkey = m["month"] if m["month"] is not None else UNKNOWN
                    label = MONTHS[m["month"] - 1].capitalize() if m["month"] else "Mois inconnu"
                    mi = QTreeWidgetItem([label, str(m["n"])])
                    mi.setData(0, Qt.UserRole, (c["id"], ykey, mkey))
                    yi.addChild(mi)
        stack = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        while stack:
            node = stack.pop()
            key = _key(node)
            if key in expanded:
                node.setExpanded(True)
            if key == current:
                select = node
            stack += [node.child(i) for i in range(node.childCount())]
        self.tree.setCurrentItem(select)
        p = select.parent()
        while p is not None:                       # la sélection reste visible
            p.setExpanded(True)
            p = p.parent()
        self.tree.blockSignals(False)
        self._node = _key(select)

    def select_node(self, collection_id=None, year=None, month=None):
        """Sélectionne un nœud du classement (utilisé par les tests et la navigation)."""
        self._node = (collection_id, year, month)
        self.refresh()

    def refresh(self):
        self._fill_tree()
        self._load_rows()

    def _load_rows(self):
        item = self.tree.currentItem()
        self._node = _key(item) if item is not None else (None, None, None)
        coll, year, month = self._node
        selected = self._selected_ids()
        rows = LibraryService(self.ctx.con, self.ctx.session).list_media(
            self.filter.text().strip(), coll, self.status.currentData(), year=year, month=month)
        self.model.set_rows(rows)
        parts, p = [], item if coll is not None else None
        while p is not None:                       # chemin affiché : « JT › 2016 › Mars »
            parts.insert(0, p.text(0))
            p = p.parent()
        where = " › ".join(parts)
        self.count.setText(f"{len(rows)} vidéo(s)" + (f" — {where}" if where else ""))
        for i, r in enumerate(rows):
            if r["id"] in selected:
                self.table.selectRow(i)
                break

    def _selected_ids(self) -> list[int]:
        return [self.model.rows[i.row()]["id"] for i in self.table.selectionModel().selectedRows()]

    def _selected(self, *_):
        ids = self._selected_ids()
        try:
            self.inspector.load(ids[0] if ids else None)
        except Exception as exc:
            show_error(self, exc)

    def _open(self, *_):
        ids = self._selected_ids()
        if ids:
            self.open_media.emit(ids[0], 0, "")

    def _visual(self):
        ids = self._selected_ids()
        if not ids:
            return
        dlg = VisualDialog(len(ids), self)
        if dlg.exec() != QDialog.Accepted:
            return
        try:
            o = dlg.options
            n = LibraryService(self.ctx.con, self.ctx.session).request_visual(
                ids, o.scenes.isChecked(), o.faces.isChecked(), o.ocr.isChecked(), o.voices.isChecked())
        except Exception as exc:
            show_error(self, exc)
            return
        if n:
            self.ctx.indexer.start()
            QMessageBox.information(self, "Analyses optionnelles",
                                    f"Analyse programmée pour {n} vidéo(s) : suivez-la dans l'onglet Indexation.")
        self.refresh()

    def _urgent(self):
        for mid in self._selected_ids():
            jobq.set_priority(self.ctx.con, mid, True)

    def _reindex(self):
        lib = LibraryService(self.ctx.con, self.ctx.session)
        for mid in self._selected_ids():
            lib.reindex(mid)
        self.refresh()

    def _remove(self):
        ids = self._selected_ids()
        if not ids:
            return
        if QMessageBox.question(self, "Retirer", f"Retirer {len(ids)} vidéo(s) de la bibliothèque ?\n"
                                "Les fichiers vidéo ne sont pas supprimés du disque.") != QMessageBox.Yes:
            return
        try:
            LibraryService(self.ctx.con, self.ctx.session).remove_media(ids)
        except Exception as exc:
            show_error(self, exc)
        self.refresh()

    def _import(self):
        dlg = ImportDialog(LibraryService(self.ctx.con, self.ctx.session).collections(), self)
        if dlg.exec() != QDialog.Accepted:
            return
        files, coll, meta = dlg.files, dlg.collection.currentData(), dlg.meta()
        v = dlg.visual
        options = dict(analyze_scenes=v.scenes.isChecked(), analyze_faces=v.faces.isChecked(),
                       analyze_ocr=v.ocr.isChecked(), analyze_voices=v.voices.isChecked())
        watch = dlg.folder if dlg.folder is not None and dlg.watch.isChecked() else None
        progress = QProgressDialog("Import en cours…", "Masquer", 0, len(files), self)
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(300)

        def job(worker):
            con = self.ctx.new_connection()
            try:
                if watch is not None:
                    from ..services.watch_service import WatchService

                    WatchService(con, self.ctx.session).add(watch, coll, meta, options)
                return LibraryService(con, self.ctx.session).import_files(
                    files, coll, meta, progress=lambda i, n, name: worker.progress.emit(i, n, name), **options)
            finally:
                con.close()

        self._worker = Worker(job, self)
        self._worker.progress.connect(lambda i, n, name: (progress.setValue(i), progress.setLabelText(name)))

        def finished(rep):
            progress.close()
            msg = f"{rep.added} vidéo(s) ajoutée(s), {rep.duplicates} doublon(s) ignoré(s)."
            if rep.errors:
                msg += f"\n{rep.errors} erreur(s) :\n" + "\n".join(rep.messages[:10])
            QMessageBox.information(self, "Import terminé", msg + "\n\nL'indexation démarre en arrière-plan.")
            self.ctx.indexer.start()
            self.refresh()

        self._worker.done.connect(finished)
        self._worker.failed.connect(lambda e: (progress.close(), show_error(self, e)))
        self._worker.start()

    # ---------- Dossiers suivis ----------
    def check_new_videos(self, startup: bool = True, after=None):
        """Revérifie les dossiers suivis en arrière-plan et propose les nouvelles vidéos (à l'ouverture, ou depuis
        « Dossiers suivis… »)."""
        from ..services.watch_service import WatchService

        if not self.ctx.session.can("library.import"):
            return
        if startup and not WatchService(self.ctx.con, self.ctx.session).has_folders():
            return
        busy = None
        if not startup:
            busy = QProgressDialog("Vérification des dossiers suivis…", None, 0, 0, self)
            busy.setWindowModality(Qt.WindowModal)
            busy.setMinimumDuration(300)

        def job(_worker):
            con = self.ctx.new_connection()
            try:
                return WatchService(con, self.ctx.session).scan()
            finally:
                con.close()

        def done(res):
            if busy:
                busy.close()
            if after:
                after()
            self.new_videos_found(res, startup)

        def failed(exc):
            if busy:
                busy.close()
            if not startup:
                show_error(self, exc)

        self._scan = Worker(job, self)
        self._scan.done.connect(done)
        self._scan.failed.connect(failed)
        self._scan.start()

    def new_videos_found(self, res, startup: bool = True):
        from ..services.watch_service import WatchService

        svc = WatchService(self.ctx.con, self.ctx.session)
        if not res.new:
            if not startup:
                msg = "Aucune nouvelle vidéo dans les dossiers suivis."
                if res.unreachable:
                    msg += "\n\nDossiers non vérifiés (disque débranché ou réseau indisponible) :\n" + \
                           "\n".join(res.unreachable)
                QMessageBox.information(self, "Dossiers suivis", msg)
            return
        folders = {r["id"]: r for r in svc.list_folders()}
        dlg = NewVideosDialog(res, folders, self)
        if dlg.exec() != QDialog.Accepted:
            return
        chosen = dlg.selected()
        if dlg.action == NewVideosDialog.IGNORE:
            svc.ignore(chosen)
            return
        progress = QProgressDialog("Import des nouvelles vidéos…", "Masquer", 0, len(chosen), self)
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(300)

        def job(worker):
            con = self.ctx.new_connection()
            try:
                return WatchService(con, self.ctx.session).import_new(
                    chosen, progress=lambda i, n, name: worker.progress.emit(i, n, name))
            finally:
                con.close()

        def finished(rep):
            progress.close()
            msg = f"{rep.added} vidéo(s) ajoutée(s), {rep.duplicates} doublon(s) ignoré(s)."
            if rep.errors:
                msg += f"\n{rep.errors} erreur(s) :\n" + "\n".join(rep.messages[:10])
            QMessageBox.information(self, "Nouvelles vidéos", msg + "\n\nL'indexation démarre en arrière-plan.")
            self.ctx.indexer.start()
            self.refresh()

        self._import_new = Worker(job, self)
        self._import_new.progress.connect(lambda i, n, name: (progress.setValue(i), progress.setLabelText(name)))
        self._import_new.done.connect(finished)
        self._import_new.failed.connect(lambda e: (progress.close(), show_error(self, e)))
        self._import_new.start()

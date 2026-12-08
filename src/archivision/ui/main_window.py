"""Fenêtre principale : navigation, barre de recherche unifiée, écrans."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMainWindow, QStackedWidget, QVBoxLayout, QWidget)

from ..indexing import jobs as jobq
from .admin_view import AdminView
from .common import SEARCH_SHORTCUT
from .context import AppContext
from .library_view import LibraryView
from .persons_view import PersonsView
from .player_view import PlayerView
from .queue_view import QueueView
from .search_view import SearchView
from .settings_view import SettingsView


class FacetCombo(QComboBox):
    """Menu déroulant dont la liste est relue à chaque ouverture (nouvelles vidéos, collections renommées…)."""

    def __init__(self, all_label: str, loader, tooltip: str):
        super().__init__()
        self.all_label = all_label
        self.loader = loader                     # () -> [(valeur, libellé), ...]
        self.setToolTip(tooltip)
        self.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.reload()

    def reload(self):
        cur = self.currentData()
        self.blockSignals(True)
        self.clear()
        self.addItem(self.all_label, None)
        try:
            for value, label in self.loader():
                self.addItem(label, value)
        except Exception:                        # droits insuffisants : seul « Toutes » reste proposé
            pass
        i = self.findData(cur)
        self.setCurrentIndex(i if i >= 0 else 0)
        self.blockSignals(False)
        if self.currentData() != cur:
            self.currentIndexChanged.emit(self.currentIndex())

    def showPopup(self):
        self.reload()
        super().showPopup()


class MainWindow(QMainWindow):
    def __init__(self, ctx: AppContext, check_folders: bool = True):
        super().__init__()
        self.ctx = ctx
        s = ctx.session
        self.setWindowTitle(f"ArchiVision — {s.display_name} ({s.role_name})")
        self.resize(1400, 860)

        central = QWidget()
        outer = QHBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setFixedWidth(200)
        outer.addWidget(self.nav)

        main = QWidget()
        ml = QVBoxLayout(main)
        top = QHBoxLayout()
        self.year_combo = FacetCombo("Toutes les années", lambda: [(y, str(y)) for y in self._facets()[0]],
                                     "Limiter la recherche aux vidéos tournées cette année-là")
        self.coll_combo = FacetCombo("Toutes les collections", lambda: self._facets()[1],
                                     "Limiter la recherche à une collection")
        for c in (self.year_combo, self.coll_combo):
            c.setEnabled(s.can("search.use"))
            c.currentIndexChanged.connect(self._filters_changed)
            top.addWidget(c)
        self.searchbar = QLineEdit()
        self.searchbar.setObjectName("searchbar")
        self.searchbar.setPlaceholderText("Rechercher une phrase dite, un bandeau (texte: ministre), ce qu'on voit "
                                          f"(voir: port), une personnalité (personne:Nom)…   ({SEARCH_SHORTCUT})")
        self.searchbar.setClearButtonEnabled(True)
        self.searchbar.returnPressed.connect(self.run_search)
        self.searchbar.setEnabled(s.can("search.use"))
        top.addWidget(self.searchbar, 1)
        ml.addLayout(top)
        self.stack = QStackedWidget()
        ml.addWidget(self.stack)
        outer.addWidget(main, 1)
        self.setCentralWidget(central)

        self.pages: dict[str, QWidget] = {}
        self.library = self.search = self.player = None
        if s.can("library.view"):
            self.library = LibraryView(ctx)
            self.library.open_media.connect(self.open_media)
            self._add("library", "Bibliothèque", self.library)
        if s.can("search.use"):
            self.search = SearchView(ctx)
            self.search.open_media.connect(self.open_media)
            self._add("search", "Recherche", self.search)
        if s.can("media.play"):
            self.player = PlayerView(ctx)
            self._add("player", "Lecteur", self.player)
        if s.can("faces.search"):
            self.persons = PersonsView(ctx)
            self.persons.open_media.connect(self.open_media)
            self._add("persons", "Personnalités", self.persons)
        if s.can("jobs.view"):
            self._add("queue", "Indexation", QueueView(ctx))
        if AdminView.visible_for(s):
            self._add("admin", "Administration", AdminView(ctx))
        self._add("settings", "Réglages", SettingsView(ctx))
        self.nav.currentRowChanged.connect(self._switch)
        self.nav.setCurrentRow(0)

        QShortcut(QKeySequence("Ctrl+K"), self, activated=lambda: (self.searchbar.setFocus(),
                                                                    self.searchbar.selectAll()))
        self.status_lbl = QLabel("")
        self.statusBar().addPermanentWidget(self.status_lbl)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(3000)
        self._last_counts = None
        self._tick()
        if check_folders and self.library is not None:
            # Nouvelles vidéos dans les dossiers suivis : vérifiées en arrière-plan juste après l'ouverture
            self._folders_timer = QTimer(self)
            self._folders_timer.setSingleShot(True)
            self._folders_timer.timeout.connect(lambda: self.library.check_new_videos(startup=True))
            self._folders_timer.start(1500)

    def _add(self, key, label, widget):
        self.pages[key] = widget
        self.stack.addWidget(widget)
        it = QListWidgetItem(label)
        it.setData(Qt.UserRole, key)
        self.nav.addItem(it)

    def _switch(self, row):
        key = self.nav.item(row).data(Qt.UserRole)
        page = self.pages[key]
        if self.player is not None and page is not self.player:
            self.player.pause()                 # on quitte l'onglet Lecteur : la vidéo se met en pause
        self.stack.setCurrentWidget(page)
        if key == "library":
            page.reload_collections()

    def show_page(self, key):
        for i in range(self.nav.count()):
            if self.nav.item(i).data(Qt.UserRole) == key:
                self.nav.setCurrentRow(i)
                return

    def _facets(self):
        from ..services.search_service import SearchService

        return SearchService(self.ctx.con, self.ctx.session).facets()

    def search_filters(self) -> dict:
        return {"year": self.year_combo.currentData(), "collection_id": self.coll_combo.currentData(),
                "collection_name": self.coll_combo.currentText() if self.coll_combo.currentData() else None}

    def run_search(self):
        if self.search and self.searchbar.text().strip():
            self.show_page("search")
            self.search.run(self.searchbar.text(), **self.search_filters())

    def _filters_changed(self, *_):
        # Nouveau filtre : on relance la recherche affichée, s'il y en a une
        if self.search and self.search.query and self.stack.currentWidget() is self.search:
            self.search.run(self.search.query, **self.search_filters())

    def open_media(self, media_id: int, position_ms: int, query: str):
        if self.player and self.player.load(media_id, position_ms, query):
            self.show_page("player")
            self.player.setFocus()

    def _tick(self):
        c = jobq.counts(self.ctx.con)
        v = jobq.video_counts(self.ctx.con)
        waiting = v.get("queued", 0) + v.get("running", 0)
        paused = jobq.is_paused(self.ctx.con)
        if waiting and not self.ctx.indexer.is_alive() and not paused:
            self.ctx.indexer.start()
        state = "en pause" if paused else ("actif" if self.ctx.indexer.is_alive() else "arrêté")
        msg = jobq.get_status(self.ctx.con)
        extra = f" · {msg[:90]}…" if msg.startswith(("Préparation", "Échec")) else ""
        self.status_lbl.setText(f"Indexeur {state} · {waiting} vidéo(s) en attente · {v.get('error', 0)} en erreur"
                                + extra)
        # rafraîchir la bibliothèque quand des tâches se terminent
        if self._last_counts is not None and c.get("done", 0) != self._last_counts.get("done", 0) \
                and self.library and self.stack.currentWidget() is self.library:
            self.library.refresh()
        self._last_counts = c

    def closeEvent(self, e):
        if getattr(self, "_folders_timer", None) is not None:
            self._folders_timer.stop()
        if self.player:
            self.player.stop()
        self.timer.stop()
        self.ctx.indexer.stop(timeout=5)
        super().closeEvent(e)

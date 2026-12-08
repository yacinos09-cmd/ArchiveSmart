"""Lecteur : vidéo, timeline à marqueurs, transcription synchronisée, points In/Out et exports."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QListWidget,
                               QListWidgetItem, QMenu, QMessageBox, QPushButton, QSlider, QSplitter, QToolButton,
                               QVBoxLayout, QWidget)

from ..services.export_service import ExportService
from ..services.library_service import LibraryService
from ..services.search_service import SearchService
from .common import fmt_ms, show_error
from .context import AppContext


class Timeline(QWidget):
    """Barre de temps : passages parlés (gris), résultats de recherche (jaune), zone In/Out (bleu), tête de lecture."""
    seek = Signal(int)

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(38)
        self.setMouseTracking(True)
        self.duration = 0
        self.position = 0
        self.speech: list[tuple[int, int]] = []
        self.markers: list[tuple[int, int]] = []
        self.in_ms: int | None = None
        self.out_ms: int | None = None
        self._hover: int | None = None

    def _x(self, ms: int) -> float:
        return 8 + (self.width() - 16) * (ms / self.duration if self.duration else 0)

    def _ms(self, x: float) -> int:
        if not self.duration:
            return 0
        return int(max(0, min(1, (x - 8) / max(1, self.width() - 16))) * self.duration)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        h = self.height()
        bar = QRectF(8, h / 2 - 6, self.width() - 16, 12)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#2a2e36"))
        p.drawRoundedRect(bar, 4, 4)
        if self.duration:
            p.setBrush(QColor("#3c414c"))
            for a, b in self.speech:
                p.drawRect(QRectF(self._x(a), bar.top(), max(1.0, self._x(b) - self._x(a)), bar.height()))
            if self.in_ms is not None:
                end = self.out_ms if self.out_ms is not None else self.position
                p.setBrush(QColor(61, 110, 224, 110))
                p.drawRect(QRectF(self._x(self.in_ms), 4, max(2.0, self._x(end) - self._x(self.in_ms)), h - 8))
            p.setBrush(QColor("#ffc94d"))
            for a, b in self.markers:
                p.drawRoundedRect(QRectF(self._x(a), bar.top() - 4, max(3.0, self._x(b) - self._x(a)),
                                         bar.height() + 8), 2, 2)
            p.setPen(QPen(QColor("#ffffff"), 2))
            x = self._x(self.position)
            p.drawLine(int(x), 2, int(x), h - 2)
            if self._hover is not None:
                p.setPen(QColor("#cfd3da"))
                p.drawText(QRectF(min(self.width() - 80, max(0, self._hover - 40)), 0, 80, 12),
                           Qt.AlignCenter, fmt_ms(self._ms(self._hover), False))
        p.end()

    def mousePressEvent(self, e):
        self.seek.emit(self._ms(e.position().x()))

    def mouseMoveEvent(self, e):
        self._hover = int(e.position().x())
        if e.buttons() & Qt.LeftButton:
            self.seek.emit(self._ms(e.position().x()))
        self.update()

    def leaveEvent(self, _):
        self._hover = None
        self.update()


class PlayerView(QWidget):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self.media_id: int | None = None
        self.query = ""
        self.fps = 25.0
        self._pending_pos: int | None = None
        self._seg_starts: list[int] = []

        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.video = QVideoWidget()
        self.video.setMinimumSize(480, 270)
        self.player.setVideoOutput(self.video)

        self.title = QLabel("Aucune vidéo")
        self.title.setObjectName("h1")
        self.timeline = Timeline()
        self.timeline.seek.connect(self.player.setPosition)
        self.time_lbl = QLabel("00:00:00.0 / 00:00:00")
        self.time_lbl.setMinimumWidth(170)

        def btn(text, tip, fn):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            return b

        self.play_btn = btn("▶", "Lecture / pause (Espace)", self.toggle)
        controls = QHBoxLayout()
        for w in (btn("⏮", "Résultat précédent (P)", lambda: self.jump_marker(-1)),
                  btn("−5 s", "Reculer de 5 s (J)", lambda: self.nudge(-5000)),
                  btn("◂", "Image précédente (←)", lambda: self.step_frame(-1)),
                  self.play_btn,
                  btn("▸", "Image suivante (→)", lambda: self.step_frame(1)),
                  btn("+5 s", "Avancer de 5 s (L)", lambda: self.nudge(5000)),
                  btn("⏭", "Résultat suivant (N)", lambda: self.jump_marker(1))):
            controls.addWidget(w)
        controls.addWidget(self.time_lbl)
        self.speed = QComboBox()
        for s in ("0.5", "0.75", "1", "1.25", "1.5", "2"):
            self.speed.addItem(f"×{s}", float(s))
        self.speed.setCurrentIndex(2)
        self.speed.currentIndexChanged.connect(lambda: self.player.setPlaybackRate(self.speed.currentData()))
        controls.addWidget(self.speed)
        self.volume = QSlider(Qt.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setValue(80)
        self.volume.setFixedWidth(90)
        self.volume.valueChanged.connect(lambda v: self.audio.setVolume(v / 100))
        self.audio.setVolume(0.8)
        controls.addWidget(QLabel("🔊"))
        controls.addWidget(self.volume)
        controls.addStretch(1)
        self.in_btn = btn("[ In", "Point d'entrée (I)", self.mark_in)
        self.out_btn = btn("Out ]", "Point de sortie (O)", self.mark_out)
        self.inout_lbl = QLabel("")
        self.inout_lbl.setObjectName("muted")
        controls.addWidget(self.in_btn)
        controls.addWidget(self.out_btn)
        controls.addWidget(self.inout_lbl)
        self.export_btn = QPushButton("Exporter ▾")
        menu = QMenu(self)
        if ctx.session.can("export.clip"):
            menu.addAction("Extrait rapide (sans ré-encodage)", lambda: self.export_clip(False))
            menu.addAction("Extrait précis à l'image (ré-encodé)", lambda: self.export_clip(True))
        if ctx.session.can("export.report"):
            menu.addAction("Sous-titres SRT…", lambda: self.export_subs(".srt"))
            menu.addAction("Sous-titres WebVTT…", lambda: self.export_subs(".vtt"))
        if ctx.session.can("export.original"):
            menu.addAction("Copie du fichier original…", self.export_original)
        self.export_btn.setMenu(menu)
        self.export_btn.setVisible(not menu.isEmpty())
        controls.addWidget(self.export_btn)

        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(self.title)
        ll.addWidget(self.video, 1)
        ll.addWidget(self.timeline)
        ll.addLayout(controls)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        hdr = QLabel("Transcription — clic : aller au passage"
                     + (" · double-clic : corriger" if ctx.session.can("transcript.edit") else ""))
        hdr.setObjectName("muted")
        rl.addWidget(hdr)
        self.transcript = QListWidget()
        self.transcript.setWordWrap(True)
        self.transcript.itemClicked.connect(lambda it: self.player.setPosition(it.data(Qt.UserRole)))
        self.transcript.itemDoubleClicked.connect(self.edit_segment)
        self._spk, self._spk_names = {}, {}
        self.transcript.setContextMenuPolicy(Qt.CustomContextMenu)
        self.transcript.customContextMenuRequested.connect(self._transcript_menu)
        rl.addWidget(self.transcript)

        split = QSplitter()
        split.addWidget(left)
        split.addWidget(right)
        split.setSizes([900, 380])
        lay = QVBoxLayout(self)
        lay.addWidget(split)

        self.player.positionChanged.connect(self._on_position)
        self.player.durationChanged.connect(self._on_duration)
        self.player.playbackStateChanged.connect(
            lambda st: self.play_btn.setText("⏸" if st == QMediaPlayer.PlayingState else "▶"))
        self.player.mediaStatusChanged.connect(self._on_status)
        self.player.errorOccurred.connect(lambda _e, msg: msg and show_error(self, f"Lecture impossible : {msg}"))

        for key, fn in (("Space", self.toggle), ("K", self.player.pause), ("J", lambda: self.nudge(-5000)),
                        ("L", lambda: self.nudge(5000)), ("Left", lambda: self.step_frame(-1)),
                        ("Right", lambda: self.step_frame(1)), ("I", self.mark_in), ("O", self.mark_out),
                        ("N", lambda: self.jump_marker(1)), ("P", lambda: self.jump_marker(-1))):
            sc = QShortcut(QKeySequence(key), self)
            sc.setContext(Qt.WidgetWithChildrenShortcut)
            sc.activated.connect(fn)

    # ---------- Chargement ----------
    def load(self, media_id: int, position_ms: int = 0, query: str = ""):
        lib = LibraryService(self.ctx.con, self.ctx.session)
        try:
            m = lib.get_media(media_id)
            path = lib.media_path(media_id)
        except Exception as exc:
            show_error(self, exc)
            return False
        if path is None:
            show_error(self, f"Le fichier « {m['file_name']} » est introuvable.\n"
                             "Branchez le disque qui le contient puis réessayez.")
            return False
        self.media_id, self.query = media_id, query
        self.fps = m["fps"] or 25.0
        self.title.setText(m["title"] or m["file_name"])
        self.timeline.in_ms = self.timeline.out_ms = None
        self.inout_lbl.setText("")
        segs = lib.segments(media_id)
        self._fill_transcript(segs)
        self.timeline.speech = [(s["start_ms"], s["end_ms"]) for s in segs]
        self.timeline.markers = SearchService(self.ctx.con, self.ctx.session).occurrences(media_id, query) \
            if query else []
        if self.player.source() == QUrl.fromLocalFile(str(path)):
            self.player.setPosition(position_ms)
        else:
            self._pending_pos = position_ms
            self.player.setSource(QUrl.fromLocalFile(str(path)))
        self.player.play()
        return True

    def _speakers(self) -> tuple[dict[int, int], dict[int, str]]:
        """(n° d'intervenant par passage, nom affiché par intervenant) si l'analyse des voix a été faite."""
        spk = {r[0]: r[1] for r in self.ctx.con.execute(
            "SELECT segment_id, speaker FROM segment_voices WHERE media_id=?", (self.media_id,))}
        names = {}
        if spk:
            from ..services.person_service import PersonService

            known = PersonService(self.ctx.con, self.ctx.session).speaker_names(self.media_id)
            names = {n: known[n][0] if n in known else f"Intervenant {n}" for n in set(spk.values()) if n}
        return spk, names

    def _fill_transcript(self, segs):
        self.transcript.clear()
        self._seg_starts = []
        terms = [t.lower() for t in self.query.replace('"', " ").split() if ":" not in t and not t.startswith("-")]
        self._spk, self._spk_names = self._speakers()
        prev = None
        for s in segs:
            who = self._spk.get(s["id"])
            label = f"[{self._spk_names[who]}]  " if who and who != prev else ""
            prev = who or prev
            it = QListWidgetItem(f"{fmt_ms(s['start_ms'], False)}   {label}{s['text']}")
            it.setData(Qt.UserRole, s["start_ms"])
            it.setData(Qt.UserRole + 1, s["id"])
            it.setData(Qt.UserRole + 2, s["text"])
            if terms and any(t in s["text"].lower() for t in terms):
                it.setForeground(QColor("#ffc94d"))
            self.transcript.addItem(it)
            self._seg_starts.append(s["start_ms"])
        if not segs:
            self.transcript.addItem("(pas encore de transcription)")

    def _transcript_menu(self, pos):
        item = self.transcript.itemAt(pos)
        seg_id = item.data(Qt.UserRole + 1) if item else None
        who = self._spk.get(seg_id) if seg_id else None
        menu = QMenu(self)
        if item is not None and item.data(Qt.UserRole) is not None:
            menu.addAction("Aller au passage", lambda: self.player.setPosition(item.data(Qt.UserRole)))
        if seg_id and self.ctx.session.can("transcript.edit"):
            menu.addAction("Corriger le texte…", lambda: self.edit_segment(item))
        if who and self.ctx.session.can("faces.manage"):
            menu.addSeparator()
            menu.addAction(f"Cette voix ({self._spk_names.get(who, who)}) est celle de…",
                           lambda: self._name_voice(who))
        elif seg_id and self.ctx.session.can("faces.manage"):
            act = menu.addAction("Voix non analysée (option « Intervenants » de la Bibliothèque)")
            act.setEnabled(False)
        if not menu.isEmpty():
            menu.exec(self.transcript.mapToGlobal(pos))

    def _name_voice(self, speaker: int):
        """Associe un intervenant de la vidéo à une personnalité (existante ou nouvelle)."""
        from ..services.person_service import PersonService

        ps = PersonService(self.ctx.con, self.ctx.session)
        persons = ps.list_persons()
        new_label = "➕ Nouvelle personnalité…"
        choices = [new_label] + [p["name"] for p in persons]
        name, ok = QInputDialog.getItem(self, "Reconnaître cette voix",
                                        f"Intervenant {speaker} : à quelle personnalité appartient cette voix ?",
                                        choices, 0 if not persons else 1, False)
        if not ok:
            return
        try:
            if name == new_label:
                name, ok = QInputDialog.getText(self, "Nouvelle personnalité", "Nom :")
                if not ok or not name.strip():
                    return
                pid = ps.create(name)
            else:
                pid = next(p["id"] for p in persons if p["name"] == name)
            ps.add_voice_from_speaker(pid, self.media_id, speaker)
        except Exception as exc:
            show_error(self, exc)
            return
        segs = LibraryService(self.ctx.con, self.ctx.session).segments(self.media_id)
        self._fill_transcript(segs)
        QMessageBox.information(self, "Voix enregistrée",
                                f"La voix de l'intervenant {speaker} est enregistrée pour « {name} ». "
                                "Ses prises de parole seront retrouvées dans toutes les vidéos analysées "
                                "(option « Intervenants »).")

    def stop(self):
        self.player.stop()

    def pause(self):
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()

    # ---------- Lecture ----------
    def _on_status(self, status):
        if status in (QMediaPlayer.LoadedMedia, QMediaPlayer.BufferedMedia) and self._pending_pos is not None:
            self.player.setPosition(self._pending_pos)
            self._pending_pos = None

    def _on_duration(self, d):
        self.timeline.duration = d
        self.timeline.update()

    def _on_position(self, pos):
        self.timeline.position = pos
        self.timeline.update()
        self.time_lbl.setText(f"{fmt_ms(pos)} / {fmt_ms(self.player.duration(), False)}")
        if self._seg_starts:
            import bisect
            i = bisect.bisect_right(self._seg_starts, pos) - 1
            if 0 <= i < self.transcript.count() and self.transcript.currentRow() != i:
                self.transcript.setCurrentRow(i)
                self.transcript.scrollToItem(self.transcript.item(i), QListWidget.PositionAtCenter)

    def toggle(self):
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def nudge(self, delta):
        self.player.setPosition(max(0, self.player.position() + delta))

    def step_frame(self, direction):
        self.player.pause()
        self.nudge(int(round(1000 / self.fps)) * direction)

    def jump_marker(self, direction):
        pos = self.player.position()
        starts = [a for a, _ in self.timeline.markers]
        target = [a for a in starts if a > pos + 500] if direction > 0 else [a for a in starts if a < pos - 1500]
        if target:
            self.player.setPosition(target[0] if direction > 0 else target[-1])

    # ---------- In / Out et exports ----------
    def mark_in(self):
        self.timeline.in_ms = self.player.position()
        if self.timeline.out_ms is not None and self.timeline.out_ms <= self.timeline.in_ms:
            self.timeline.out_ms = None
        self._update_inout()

    def mark_out(self):
        self.timeline.out_ms = self.player.position()
        if self.timeline.in_ms is None or self.timeline.in_ms >= self.timeline.out_ms:
            self.timeline.in_ms = max(0, self.timeline.out_ms - 10_000)
        self._update_inout()

    def _update_inout(self):
        a, b = self.timeline.in_ms, self.timeline.out_ms
        self.inout_lbl.setText(f"{fmt_ms(a)} → {fmt_ms(b) if b is not None else '…'}")
        self.timeline.update()

    def export_clip(self, precise: bool):
        a, b = self.timeline.in_ms, self.timeline.out_ms
        if a is None or b is None:
            show_error(self, "Placez d'abord un point d'entrée (I) et un point de sortie (O).")
            return
        name = f"{self.title.text()}_{fmt_ms(a, False).replace(':', '-')}.mp4"
        dst, _ = QFileDialog.getSaveFileName(self, "Enregistrer l'extrait", name, "Vidéo MP4 (*.mp4);;MOV (*.mov)")
        if not dst:
            return
        try:
            ExportService(self.ctx.con, self.ctx.session).clip(self.media_id, a, b, Path(dst), precise)
            QMessageBox.information(self, "Export", f"Extrait enregistré :\n{dst}")
        except Exception as exc:
            show_error(self, exc)

    def export_subs(self, ext):
        dst, _ = QFileDialog.getSaveFileName(self, "Sous-titres", self.title.text() + ext, f"*{ext}")
        if dst:
            try:
                ExportService(self.ctx.con, self.ctx.session).subtitles(self.media_id, Path(dst))
            except Exception as exc:
                show_error(self, exc)

    def export_original(self):
        dst = QFileDialog.getExistingDirectory(self, "Copier l'original vers…")
        if dst:
            lib = LibraryService(self.ctx.con, self.ctx.session)
            src = lib.media_path(self.media_id)
            try:
                ExportService(self.ctx.con, self.ctx.session).original(self.media_id, Path(dst) / src.name)
            except Exception as exc:
                show_error(self, exc)

    def edit_segment(self, item: QListWidgetItem):
        seg_id = item.data(Qt.UserRole + 1)
        if seg_id is None or not self.ctx.session.can("transcript.edit"):
            return
        current = item.data(Qt.UserRole + 2) or item.text().split("   ", 1)[-1]
        text, ok = QInputDialog.getMultiLineText(self, "Corriger la transcription", "Texte :", current)
        if ok and text.strip() and text.strip() != current:
            try:
                LibraryService(self.ctx.con, self.ctx.session).edit_segment(seg_id, text)
                label = item.text().split("   ", 1)[-1][:-len(current)] if item.text().endswith(current) else ""
                item.setText(f"{fmt_ms(item.data(Qt.UserRole), False)}   {label}{text.strip()}")
                item.setData(Qt.UserRole + 2, text.strip())
            except Exception as exc:
                show_error(self, exc)

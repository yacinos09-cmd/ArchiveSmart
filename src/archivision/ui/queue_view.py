"""Écran File d'indexation : tâches, progression, pause/reprise, priorités, jauges système."""
from __future__ import annotations

import psutil
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QProgressBar, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ..indexing import jobs as jobq
from .common import fmt_ms, set_primary
from .context import AppContext

STATUS = {"queued": "En file", "running": "En cours", "error": "Erreur"}


class QueueView(QWidget):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        can_manage = ctx.session.can("jobs.manage")
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.state = QLabel("")
        self.state.setObjectName("h1")
        self.pause_btn = set_primary(QPushButton("Mettre en pause"))
        self.pause_btn.clicked.connect(self._toggle_pause)
        self.retry_btn = QPushButton("Relancer les erreurs")
        self.retry_btn.clicked.connect(lambda: (jobq.retry_errors(ctx.con), ctx.indexer.start(), self.refresh()))
        self.urgent_btn = QPushButton("Traiter en priorité")
        self.urgent_btn.clicked.connect(self._urgent)
        for b in (self.pause_btn, self.retry_btn, self.urgent_btn):
            b.setVisible(can_manage)
        top.addWidget(self.state, 1)
        top.addWidget(self.urgent_btn)
        top.addWidget(self.retry_btn)
        top.addWidget(self.pause_btn)
        lay.addLayout(top)

        gauges = QHBoxLayout()
        self.cpu, self.ram, self.idx = QProgressBar(), QProgressBar(), QLabel("")
        self.cpu.setFormat("CPU %p %")
        self.ram.setFormat("RAM %p %")
        self.idx.setObjectName("muted")
        gauges.addWidget(QLabel("Système :"))
        gauges.addWidget(self.cpu)
        gauges.addWidget(self.ram)
        gauges.addWidget(self.idx, 1)
        lay.addLayout(gauges)
        self.status_msg = QLabel("")
        self.status_msg.setWordWrap(True)
        self.status_msg.setObjectName("muted")
        lay.addWidget(self.status_msg)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Vidéo", "Étape", "État", "Progression", "Durée vidéo", "Erreur"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.Stretch)
        lay.addWidget(self.table)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(2000)
        psutil.cpu_percent(None)

    def _toggle_pause(self):
        jobq.set_paused(self.ctx.con, not jobq.is_paused(self.ctx.con))
        self.ctx.indexer.start()
        self.refresh()

    def _urgent(self):
        for r in {i.row() for i in self.table.selectedIndexes()}:
            mid = self.table.item(r, 0).data(Qt.UserRole)
            jobq.set_priority(self.ctx.con, mid, True)
        self.refresh()

    def refresh(self):
        if not self.isVisible():
            return
        con = self.ctx.con
        paused = jobq.is_paused(con)
        c = jobq.video_counts(con)
        waiting = c.get("queued", 0) + c.get("running", 0)
        if paused:
            txt = f"En pause — {waiting} vidéo(s) en attente"
        elif waiting:
            txt = f"Indexation en cours — {waiting} vidéo(s) restante(s)"
        else:
            txt = "Tout est indexé"
        if c.get("error"):
            txt += f" · {c['error']} vidéo(s) en erreur (bouton « Relancer les erreurs »)"
        self.state.setText(txt)
        self.status_msg.setText(jobq.get_status(con))
        self.pause_btn.setText("Reprendre" if paused else "Mettre en pause")
        self.cpu.setValue(int(psutil.cpu_percent(None)))
        self.ram.setValue(int(psutil.virtual_memory().percent))
        pid = self.ctx.indexer.pid()
        if pid and self.ctx.indexer.is_alive():
            try:
                p = psutil.Process(pid)
                self.idx.setText(f"Indexeur : {p.memory_info().rss / 2**20:.0f} Mo de RAM")
            except psutil.Error:
                self.idx.setText("")
        else:
            self.idx.setText("Indexeur arrêté")

        rows = jobq.overview(con)
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            name = QTableWidgetItem(r["title"] or r["file_name"])
            name.setData(Qt.UserRole, r["media_id"])
            self.table.setItem(i, 0, name)
            self.table.setItem(i, 1, QTableWidgetItem(jobq.STEP_LABELS.get(r["step"], r["step"])))
            st = QTableWidgetItem(STATUS.get(r["status"], r["status"]) + (" (prioritaire)" if r["priority"] < 0 else ""))
            if r["status"] == "error":
                st.setForeground(Qt.red)
            self.table.setItem(i, 2, st)
            bar = QProgressBar()
            bar.setValue(int(r["progress"] * 100))
            self.table.setCellWidget(i, 3, bar)
            self.table.setItem(i, 4, QTableWidgetItem(fmt_ms(r["duration_ms"], False) if r["duration_ms"] else ""))
            self.table.setItem(i, 5, QTableWidgetItem(r["error"] or ""))

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh()

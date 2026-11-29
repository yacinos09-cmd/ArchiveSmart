"""Réglages : profil matériel, modèle de transcription, limites de ressources, compte."""
from __future__ import annotations

import os

from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGroupBox, QLabel, QMessageBox, QPushButton,
                               QSpinBox, QVBoxLayout, QWidget)

from ..ai.hardware import PROFILE_LABELS, system_summary
from ..config import Settings, data_root
from .common import set_primary, show_error
from .context import AppContext
from .login_dialog import ChangePasswordDialog

LANGS = [("auto", "Détection automatique"), ("fr", "Français"), ("en", "Anglais"), ("ar", "Arabe"),
         ("so", "Somali"), ("es", "Espagnol"),
         ("de", "Allemand"), ("it", "Italien"), ("pt", "Portugais")]
MODELS = [("auto", "Automatique selon le profil"), ("large-v3-turbo", "large-v3-turbo (précis, GPU conseillé)"),
          ("medium", "medium"), ("small", "small (rapide sur CPU)"), ("base", "base (très rapide, moins précis)")]


class SettingsView(QWidget):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        lay = QVBoxLayout(self)

        acc = QGroupBox("Mon compte")
        al = QFormLayout(acc)
        al.addRow("Connecté en tant que", QLabel(f"{ctx.session.display_name} ({ctx.session.role_name})"))
        pw = QPushButton("Changer mon mot de passe…")
        pw.clicked.connect(lambda: ChangePasswordDialog(ctx.con, ctx.session, self).exec())
        al.addRow("", pw)
        lay.addWidget(acc)

        info = system_summary()
        gpu = info["gpu"]
        hw = QGroupBox("Matériel détecté")
        hl = QFormLayout(hw)
        hl.addRow("Processeur", QLabel(f"{info['cpu_count']} cœurs logiques"))
        hl.addRow("Mémoire", QLabel(f"{info['ram_total_gb']} Go"))
        gpu_txt = "Aucun GPU NVIDIA/CUDA détecté : indexation sur processeur"
        if gpu:
            vram = f", {gpu['vram_total_gb']:.1f} Go de VRAM" if gpu.get("vram_total_gb") else ""
            gpu_txt = f"{gpu['name']}{vram}"
            if info.get("gpu_blocker"):
                gpu_txt += " — inutilisable pour l'instant : bibliothèques CUDA absentes (voir pack GPU)"
        hl.addRow("GPU", QLabel(gpu_txt))
        hl.addRow("Données", QLabel(str(data_root())))
        lay.addWidget(hw)

        s = Settings.load()
        self.box = QGroupBox("Indexation")
        fl = QFormLayout(self.box)
        self.profile = QComboBox()
        self.profile.addItem(f"Automatique (recommandé : {PROFILE_LABELS[info['profile']]})", "auto")
        for k, v in PROFILE_LABELS.items():
            self.profile.addItem(v, k)
        self.model = QComboBox()
        for k, v in MODELS:
            self.model.addItem(v, k)
        self.lang = QComboBox()
        for k, v in LANGS:
            self.lang.addItem(v, k)
        self.threads = QSpinBox()
        self.threads.setRange(1, os.cpu_count() or 4)
        self.thumbs = QSpinBox()
        self.thumbs.setRange(2, 120)
        self.thumbs.setSuffix(" s")
        self.low = QCheckBox("Priorité basse (l'ordinateur reste fluide)")
        self.battery = QCheckBox("Mettre en pause sur batterie")
        fl.addRow("Profil matériel", self.profile)
        fl.addRow("Modèle de transcription", self.model)
        fl.addRow("Langue des archives", self.lang)
        fl.addRow("Threads processeur max.", self.threads)
        fl.addRow("Une vignette toutes les", self.thumbs)
        fl.addRow("", self.low)
        fl.addRow("", self.battery)
        save = set_primary(QPushButton("Enregistrer et redémarrer l'indexeur"))
        save.clicked.connect(self.save)
        fl.addRow("", save)
        lay.addWidget(self.box)
        lay.addStretch(1)

        self.profile.setCurrentIndex(max(0, self.profile.findData(s.hardware_profile)))
        self.model.setCurrentIndex(max(0, self.model.findData(s.whisper_model)))
        self.lang.setCurrentIndex(max(0, self.lang.findData(s.language)))
        self.threads.setValue(s.cpu_threads)
        self.thumbs.setValue(s.thumbs_every_s)
        self.low.setChecked(s.low_priority)
        self.battery.setChecked(s.pause_on_battery)
        self.box.setEnabled(ctx.session.can("settings.hardware"))

    def save(self):
        s = Settings.load()
        s.hardware_profile = self.profile.currentData()
        s.whisper_model = self.model.currentData()
        s.language = self.lang.currentData()
        s.cpu_threads = self.threads.value()
        s.thumbs_every_s = self.thumbs.value()
        s.low_priority = self.low.isChecked()
        s.pause_on_battery = self.battery.isChecked()
        try:
            s.save()
            self.ctx.indexer.restart()
        except Exception as exc:
            show_error(self, exc)
            return
        QMessageBox.information(self, "Réglages", "Réglages enregistrés. Ils s'appliquent aux prochaines tâches.")

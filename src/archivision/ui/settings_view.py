"""Réglages : profil matériel, modèle de transcription, limites de ressources, compte."""
from __future__ import annotations

import os
import sys

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox, QLabel, QMessageBox,
                               QPushButton, QSpinBox, QVBoxLayout, QWidget)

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
        hl.addRow("Processeur", QLabel(f"{info['machine']} — {info['cpu_count']} cœurs logiques"))
        hl.addRow("Mémoire", QLabel(f"{info['ram_total_gb']} Go"))
        gpu_txt = ("macOS : transcription et analyse des images sur le processeur (CUDA n'existe pas sur Mac)"
                   if sys.platform == "darwin" else "Aucun GPU NVIDIA/CUDA détecté : indexation sur processeur")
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
            if sys.platform != "darwin" or k == "cpu":       # pas de profil GPU NVIDIA sur Mac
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
        self.scenes_default = QCheckBox("Analyse visuelle (objets, lieux, scènes) cochée par défaut à l'import")
        self.faces_default = QCheckBox("Détection des visages (personnalités) cochée par défaut à l'import")
        self.frame_every = QSpinBox()
        self.frame_every.setRange(1, 30)
        self.frame_every.setSuffix(" s")
        self.visual_thr = QDoubleSpinBox()
        self.visual_thr.setRange(0.0, 0.30)
        self.visual_thr.setSingleStep(0.01)
        self.visual_thr.setDecimals(3)
        self.visual_thr.setToolTip("Score SigLIP minimal d'un résultat « image ». Plus haut : moins de résultats.")
        self.face_thr = QDoubleSpinBox()
        self.face_thr.setRange(0.25, 0.90)
        self.face_thr.setSingleStep(0.05)
        self.face_thr.setDecimals(2)
        self.face_thr.setToolTip("Ressemblance minimale d'un visage (0,36 conseillé par OpenCV).")
        self.ocr_default = QCheckBox("Texte à l'écran (bandeaux, titres) coché par défaut à l'import")
        self.voices_default = QCheckBox("Intervenants et voix cochés par défaut à l'import")
        self.ocr_every = QSpinBox()
        self.ocr_every.setRange(1, 30)
        self.ocr_every.setSuffix(" s")
        self.ocr_every.setToolTip("Un bandeau reste généralement affiché 5 à 10 s : 4 s suffit à ne pas en manquer.")
        self.voice_thr = QDoubleSpinBox()
        self.voice_thr.setRange(0.20, 0.90)
        self.voice_thr.setSingleStep(0.05)
        self.voice_thr.setDecimals(2)
        self.voice_thr.setToolTip("Ressemblance minimale entre deux voix (0,45 par défaut). Plus haut : moins de "
                                  "résultats mais plus sûrs ; s'applique aussi au regroupement des intervenants.")
        fl.addRow("Analyses optionnelles", self.scenes_default)
        fl.addRow("", self.faces_default)
        fl.addRow("", self.ocr_default)
        fl.addRow("", self.voices_default)
        fl.addRow("Une image analysée toutes les", self.frame_every)
        fl.addRow("Seuil recherche visuelle", self.visual_thr)
        fl.addRow("Seuil ressemblance visages", self.face_thr)
        fl.addRow("Lecture du texte à l'écran toutes les", self.ocr_every)
        fl.addRow("Seuil ressemblance voix", self.voice_thr)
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
        self.scenes_default.setChecked(s.analyze_scenes_default)
        self.faces_default.setChecked(s.analyze_faces_default)
        self.frame_every.setValue(s.frame_every_s)
        self.visual_thr.setValue(s.visual_threshold)
        self.face_thr.setValue(s.face_threshold)
        self.ocr_default.setChecked(s.analyze_ocr_default)
        self.voices_default.setChecked(s.analyze_voices_default)
        self.ocr_every.setValue(s.ocr_every_s)
        self.voice_thr.setValue(s.voice_threshold)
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
        s.analyze_scenes_default = self.scenes_default.isChecked()
        s.analyze_faces_default = self.faces_default.isChecked()
        s.frame_every_s = self.frame_every.value()
        s.visual_threshold = round(self.visual_thr.value(), 3)
        s.face_threshold = round(self.face_thr.value(), 2)
        s.analyze_ocr_default = self.ocr_default.isChecked()
        s.analyze_voices_default = self.voices_default.isChecked()
        s.ocr_every_s = self.ocr_every.value()
        s.voice_threshold = round(self.voice_thr.value(), 2)
        s.speaker_threshold = s.voice_threshold
        try:
            s.save()
            self.ctx.indexer.restart()
        except Exception as exc:
            show_error(self, exc)
            return
        QMessageBox.information(self, "Réglages", "Réglages enregistrés. Ils s'appliquent aux prochaines tâches.")

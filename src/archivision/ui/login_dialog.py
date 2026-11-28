"""Connexion, premier lancement (création de l'administrateur), changement de mot de passe, récupération."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QVBoxLayout)

from ..ai.hardware import PROFILE_LABELS, system_summary
from ..services import auth_service as auth
from .common import set_primary, show_error


def _pw() -> QLineEdit:
    e = QLineEdit()
    e.setEchoMode(QLineEdit.Password)
    return e


class FirstRunDialog(QDialog):
    def __init__(self, con, parent=None):
        super().__init__(parent)
        self.con = con
        self.setWindowTitle("ArchiVision — premier lancement")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        title = QLabel("Bienvenue dans ArchiVision")
        title.setObjectName("h1")
        lay.addWidget(title)
        info = system_summary()
        gpu = info["gpu"]["name"] if info["gpu"] else "aucun GPU NVIDIA détecté"
        hw = QLabel(f"Matériel : {info['cpu_count']} cœurs, {info['ram_total_gb']} Go de RAM, {gpu}.\n"
                    f"Profil d'indexation proposé : {PROFILE_LABELS[info['profile']]} (modifiable dans Réglages).")
        hw.setObjectName("muted")
        hw.setWordWrap(True)
        lay.addWidget(hw)
        lay.addWidget(QLabel("Créez le compte administrateur :"))
        form = QFormLayout()
        self.user = QLineEdit("admin")
        self.name = QLineEdit()
        self.pw1, self.pw2 = _pw(), _pw()
        form.addRow("Identifiant", self.user)
        form.addRow("Nom affiché", self.name)
        form.addRow("Mot de passe", self.pw1)
        form.addRow("Confirmation", self.pw2)
        lay.addLayout(form)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        set_primary(btns.button(QDialogButtonBox.Ok)).setText("Créer le compte")
        btns.accepted.connect(self._create)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _create(self):
        if self.pw1.text() != self.pw2.text():
            show_error(self, "Les deux mots de passe ne correspondent pas.")
            return
        try:
            code = auth.create_first_admin(self.con, self.user.text(), self.pw1.text(), self.name.text())
        except Exception as exc:
            show_error(self, exc)
            return
        QGuiApplication.clipboard().setText(code)
        QMessageBox.information(
            self, "Code de récupération",
            f"Notez ce code de récupération et conservez-le en lieu sûr :\n\n    {code}\n\n"
            "Il permet de réinitialiser le mot de passe administrateur. Il ne sera plus jamais affiché "
            "(il vient d'être copié dans le presse-papiers).")
        self.accept()


class LoginDialog(QDialog):
    def __init__(self, con, parent=None):
        super().__init__(parent)
        self.con = con
        self.session: auth.Session | None = None
        self.setWindowTitle("ArchiVision — connexion")
        self.setMinimumWidth(380)
        lay = QVBoxLayout(self)
        title = QLabel("ArchiVision")
        title.setObjectName("h1")
        lay.addWidget(title, alignment=Qt.AlignHCenter)
        form = QFormLayout()
        self.user = QLineEdit()
        self.pw = _pw()
        form.addRow("Identifiant", self.user)
        form.addRow("Mot de passe", self.pw)
        lay.addLayout(form)
        self.msg = QLabel("")
        self.msg.setStyleSheet("color:#ff8a80")
        self.msg.setWordWrap(True)
        lay.addWidget(self.msg)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        set_primary(btns.button(QDialogButtonBox.Ok)).setText("Se connecter")
        btns.accepted.connect(self._login)
        btns.rejected.connect(self.reject)
        forgot = QPushButton("Mot de passe administrateur oublié…")
        forgot.setFlat(True)
        forgot.clicked.connect(lambda: RecoveryDialog(self.con, self).exec())
        lay.addWidget(btns)
        lay.addWidget(forgot, alignment=Qt.AlignRight)

    def _login(self):
        try:
            self.session = auth.login(self.con, self.user.text(), self.pw.text())
        except auth.AuthError as exc:
            self.msg.setText(str(exc))
            self.pw.clear()
            self.pw.setFocus()
            return
        if self.session.must_change_pw:
            dlg = ChangePasswordDialog(self.con, self.session, self, forced=True, current=self.pw.text())
            if dlg.exec() != QDialog.Accepted:
                self.session = None
                return
        self.accept()


class ChangePasswordDialog(QDialog):
    def __init__(self, con, session, parent=None, forced: bool = False, current: str = ""):
        super().__init__(parent)
        self.con, self.session = con, session
        self.setWindowTitle("Changer le mot de passe")
        lay = QVBoxLayout(self)
        if forced:
            lay.addWidget(QLabel("Pour votre première connexion, choisissez un nouveau mot de passe."))
        form = QFormLayout()
        self.old, self.new1, self.new2 = _pw(), _pw(), _pw()
        self.old.setText(current)
        if not forced:
            form.addRow("Mot de passe actuel", self.old)
        form.addRow("Nouveau mot de passe", self.new1)
        form.addRow("Confirmation", self.new2)
        lay.addLayout(form)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self._save)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _save(self):
        if self.new1.text() != self.new2.text():
            show_error(self, "Les deux mots de passe ne correspondent pas.")
            return
        try:
            auth.change_password(self.con, self.session, self.old.text(), self.new1.text())
        except Exception as exc:
            show_error(self, exc)
            return
        self.accept()


class RecoveryDialog(QDialog):
    def __init__(self, con, parent=None):
        super().__init__(parent)
        self.con = con
        self.setWindowTitle("Récupération du compte administrateur")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.code, self.user, self.pw = QLineEdit(), QLineEdit(), _pw()
        self.code.setPlaceholderText("XXXX-XXXX-XXXX-XXXX")
        form.addRow("Code de récupération", self.code)
        form.addRow("Identifiant administrateur", self.user)
        form.addRow("Nouveau mot de passe", self.pw)
        lay.addLayout(form)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self._go)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _go(self):
        try:
            auth.reset_admin_with_recovery(self.con, self.code.text(), self.user.text(), self.pw.text())
        except Exception as exc:
            show_error(self, exc)
            return
        QMessageBox.information(self, "ArchiVision", "Mot de passe réinitialisé. Vous pouvez vous connecter.")
        self.accept()

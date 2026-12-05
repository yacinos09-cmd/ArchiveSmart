"""Administration : utilisateurs, rôles (matrice de permissions), collections et accès, journal d'audit."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMessageBox, QPushButton, QSplitter, QTableWidget, QTableWidgetItem,
                               QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ..domain.permissions import PERMISSIONS
from ..services.admin_service import AdminService
from .common import set_primary, show_error
from .context import AppContext

ACCESS = {"none": "Aucun accès", "read": "Lecture", "write": "Lecture et modification"}


def _table(headers):
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.verticalHeader().setVisible(False)
    t.horizontalHeader().setStretchLastSection(True)
    return t


def _access_combo(current="read"):
    c = QComboBox()
    for k, v in ACCESS.items():
        c.addItem(v, k)
    c.setCurrentIndex(c.findData(current))
    return c


class UserDialog(QDialog):
    def __init__(self, roles, user=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Modifier l'utilisateur" if user else "Nouvel utilisateur")
        lay = QFormLayout(self)
        self.username = QLineEdit(user["username"] if user else "")
        self.username.setEnabled(user is None)
        self.display = QLineEdit(user["display_name"] if user else "")
        self.role = QComboBox()
        for r in roles:
            self.role.addItem(r["name"], r["id"])
        if user:
            self.role.setCurrentIndex(self.role.findData(user["role_id"]))
        self.active = QCheckBox("Compte actif")
        self.active.setChecked(bool(user["active"]) if user else True)
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        lay.addRow("Identifiant", self.username)
        lay.addRow("Nom affiché", self.display)
        lay.addRow("Rôle", self.role)
        if user is None:
            lay.addRow("Mot de passe provisoire", self.password)
            lay.addRow("", QLabel("L'utilisateur devra le changer à sa première connexion."))
        lay.addRow("", self.active)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addRow(btns)


class UsersTab(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        lay = QVBoxLayout(self)
        bar = QHBoxLayout()
        for label, fn in (("Ajouter…", self.add), ("Modifier…", self.edit),
                          ("Réinitialiser le mot de passe…", self.reset), ("Supprimer", self.delete)):
            b = QPushButton(label)
            b.clicked.connect(fn)
            bar.addWidget(b)
        bar.addStretch(1)
        lay.addLayout(bar)
        self.table = _table(["Identifiant", "Nom", "Rôle", "État", "Dernière connexion"])
        self.table.doubleClicked.connect(self.edit)
        lay.addWidget(self.table)
        self.refresh()

    def svc(self):
        return AdminService(self.ctx.con, self.ctx.session)

    def refresh(self):
        self.users = self.svc().list_users()
        self.table.setRowCount(len(self.users))
        for i, u in enumerate(self.users):
            state = "Actif" if u["active"] else "Désactivé"
            for j, v in enumerate((u["username"], u["display_name"], u["role_name"], state, u["last_login_at"] or "—")):
                self.table.setItem(i, j, QTableWidgetItem(v or ""))
        self.table.resizeColumnsToContents()

    def _current(self):
        r = self.table.currentRow()
        return self.users[r] if 0 <= r < len(self.users) else None

    def add(self):
        dlg = UserDialog(self.svc().list_roles(), None, self)
        if dlg.exec() == QDialog.Accepted:
            try:
                uid = self.svc().create_user(dlg.username.text(), dlg.password.text(), dlg.role.currentData(),
                                             dlg.display.text())
                if not dlg.active.isChecked():
                    self.svc().update_user(uid, active=False)
            except Exception as exc:
                show_error(self, exc)
            self.refresh()

    def edit(self, *_):
        u = self._current()
        if not u:
            return
        dlg = UserDialog(self.svc().list_roles(), u, self)
        if dlg.exec() == QDialog.Accepted:
            try:
                self.svc().update_user(u["id"], role_id=dlg.role.currentData(), active=dlg.active.isChecked(),
                                       display_name=dlg.display.text())
            except Exception as exc:
                show_error(self, exc)
            self.refresh()

    def reset(self):
        u = self._current()
        if not u:
            return
        pw, ok = QInputDialog.getText(self, "Réinitialiser", f"Mot de passe provisoire pour {u['username']} :",
                                      QLineEdit.Password)
        if ok:
            try:
                self.svc().reset_password(u["id"], pw)
                QMessageBox.information(self, "ArchiVision", "Mot de passe réinitialisé ; il devra être changé "
                                                             "à la prochaine connexion.")
            except Exception as exc:
                show_error(self, exc)

    def delete(self):
        u = self._current()
        if u and QMessageBox.question(self, "Supprimer", f"Supprimer le compte {u['username']} ?\n"
                                      "Astuce : désactiver le compte conserve son historique.") == QMessageBox.Yes:
            try:
                self.svc().delete_user(u["id"])
            except Exception as exc:
                show_error(self, exc)
            self.refresh()


class RolesTab(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.role = None
        split = QSplitter()
        left = QWidget()
        ll = QVBoxLayout(left)
        self.list = QListWidget()
        self.list.currentItemChanged.connect(self._load)
        ll.addWidget(self.list)
        row = QHBoxLayout()
        new = QPushButton("Nouveau rôle…")
        new.clicked.connect(self.new)
        dele = QPushButton("Supprimer")
        dele.clicked.connect(self.delete)
        row.addWidget(new)
        row.addWidget(dele)
        ll.addLayout(row)
        split.addWidget(left)

        right = QWidget()
        rl = QVBoxLayout(right)
        form = QFormLayout()
        self.name, self.desc = QLineEdit(), QLineEdit()
        self.access = _access_combo()
        self.access.setToolTip("Accès aux collections non restreintes et aux vidéos sans collection.\n"
                               "Les collections restreintes ne sont visibles que via leurs accès explicites.")
        form.addRow("Nom", self.name)
        form.addRow("Description", self.desc)
        form.addRow("Accès par défaut", self.access)
        rl.addLayout(form)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Permission", "Code"])
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        groups = {}
        for code, domain, label in PERMISSIONS:
            if domain not in groups:
                g = QTreeWidgetItem([domain])
                g.setFlags(g.flags() | Qt.ItemIsAutoTristate | Qt.ItemIsUserCheckable)
                self.tree.addTopLevelItem(g)
                groups[domain] = g
            it = QTreeWidgetItem([label, code])
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(0, Qt.Unchecked)
            it.setData(0, Qt.UserRole, code)
            groups[domain].addChild(it)
        self.tree.expandAll()
        rl.addWidget(self.tree)
        self.save_btn = set_primary(QPushButton("Enregistrer le rôle"))
        self.save_btn.clicked.connect(self.save)
        rl.addWidget(self.save_btn)
        split.addWidget(right)
        split.setSizes([260, 700])
        QVBoxLayout(self).addWidget(split)
        self.refresh()

    def svc(self):
        return AdminService(self.ctx.con, self.ctx.session)

    def refresh(self, select_id=None):
        self.list.blockSignals(True)
        self.list.clear()
        for r in self.svc().list_roles():
            it = QListWidgetItem(f"{r['name']}  ({r['n_users']})")
            it.setData(Qt.UserRole, dict(r))
            self.list.addItem(it)
            if r["id"] == select_id:
                self.list.setCurrentItem(it)
        self.list.blockSignals(False)
        if self.list.currentItem() is None and self.list.count():
            self.list.setCurrentRow(0)
        else:
            self._load(self.list.currentItem())

    def _items(self):
        for i in range(self.tree.topLevelItemCount()):
            g = self.tree.topLevelItem(i)
            for j in range(g.childCount()):
                yield g.child(j)

    def _load(self, item, *_):
        if item is None:
            return
        self.role = item.data(Qt.UserRole)
        perms = self.svc().role_permissions(self.role["id"])
        system = bool(self.role["is_system"])
        self.name.setText(self.role["name"])
        self.desc.setText(self.role["description"] or "")
        self.access.setCurrentIndex(self.access.findData(self.role["default_access"]))
        for it in self._items():
            it.setCheckState(0, Qt.Checked if system or it.data(0, Qt.UserRole) in perms else Qt.Unchecked)
            it.setDisabled(system)
        self.name.setEnabled(not system)
        self.access.setEnabled(not system)

    def save(self):
        if not self.role:
            return
        perms = {it.data(0, Qt.UserRole) for it in self._items() if it.checkState(0) == Qt.Checked}
        system = bool(self.role["is_system"])
        try:
            self.svc().update_role(self.role["id"], permissions=None if system else perms,
                                   name=None if system else self.name.text(), description=self.desc.text(),
                                   default_access=None if system else self.access.currentData())
        except Exception as exc:
            show_error(self, exc)
        self.refresh(self.role["id"])

    def new(self):
        name, ok = QInputDialog.getText(self, "Nouveau rôle", "Nom du rôle :")
        if ok and name.strip():
            try:
                rid = self.svc().create_role(name, permissions={"library.view", "search.use", "media.play"})
                self.refresh(rid)
            except Exception as exc:
                show_error(self, exc)

    def delete(self):
        if self.role and QMessageBox.question(self, "Supprimer", f"Supprimer le rôle {self.role['name']} ?") \
                == QMessageBox.Yes:
            try:
                self.svc().delete_role(self.role["id"])
            except Exception as exc:
                show_error(self, exc)
            self.refresh()


class DeleteCollectionDialog(QDialog):
    """Suppression d'une collection : choix de la destination de ses vidéos (jamais supprimées)."""

    def __init__(self, coll: dict, others, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Supprimer la collection")
        lay = QVBoxLayout(self)
        n = coll["n_media"]
        msg = QLabel(f"Supprimer la collection « {coll['name']} » ?\n\nSes {n} vidéo(s) restent dans la "
                     "bibliothèque (fichiers, transcriptions et analyses conservés) et seront rangées dans :")
        msg.setWordWrap(True)
        lay.addWidget(msg)
        self.target = QComboBox()
        self.target.addItem("(aucune collection)", None)
        for c in others:
            self.target.addItem(c["name"] + ("  🔒" if c["restricted"] else ""), c["id"])
        if coll["restricted"] and n:
            restricted = [i for i in range(1, self.target.count()) if "🔒" in self.target.itemText(i)]
            if restricted:
                self.target.setCurrentIndex(restricted[0])
            warn = QLabel("⚠ Cette collection est restreinte : sans collection ou dans une collection ouverte, ses "
                          "vidéos deviendront visibles des rôles qui voient les vidéos non restreintes.")
            warn.setWordWrap(True)
            warn.setStyleSheet("color: #e0a030;")
            lay.addWidget(self.target)
            lay.addWidget(warn)
        else:
            lay.addWidget(self.target)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.button(QDialogButtonBox.Ok).setText("Supprimer la collection")
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)


class CollectionsTab(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.coll = None
        split = QSplitter()
        left = QWidget()
        ll = QVBoxLayout(left)
        self.list = QListWidget()
        self.list.currentItemChanged.connect(self._load)
        ll.addWidget(self.list)
        new = QPushButton("Nouvelle collection…")
        new.clicked.connect(self.new)
        ll.addWidget(new)
        row0 = QHBoxLayout()
        self.rename_btn = QPushButton("Renommer…")
        self.rename_btn.clicked.connect(self.rename)
        self.delete_btn = QPushButton("Supprimer…")
        self.delete_btn.clicked.connect(self.delete)
        row0.addWidget(self.rename_btn)
        row0.addWidget(self.delete_btn)
        ll.addLayout(row0)
        split.addWidget(left)

        right = QWidget()
        rl = QVBoxLayout(right)
        self.restricted = QCheckBox("Collection restreinte (invisible sauf accès explicite ci-dessous)")
        self.restricted.toggled.connect(self._restricted)
        rl.addWidget(self.restricted)
        self.acl = _table(["Type", "Rôle / utilisateur", "Niveau"])
        rl.addWidget(self.acl)
        row = QHBoxLayout()
        self.kind = QComboBox()
        self.kind.addItems(["Rôle", "Utilisateur"])
        self.kind.currentIndexChanged.connect(self._fill_targets)
        self.target = QComboBox()
        self.level = _access_combo("read")
        add = QPushButton("Ajouter / modifier")
        add.clicked.connect(self.add_acl)
        rem = QPushButton("Retirer la ligne")
        rem.clicked.connect(self.remove_acl)
        for w in (self.kind, self.target, self.level, add, rem):
            row.addWidget(w)
        rl.addLayout(row)
        split.addWidget(right)
        split.setSizes([260, 700])
        QVBoxLayout(self).addWidget(split)
        self._fill_targets()
        self.refresh()

    def svc(self):
        return AdminService(self.ctx.con, self.ctx.session)

    def _fill_targets(self):
        self.target.clear()
        if self.kind.currentIndex() == 0:
            for r in self.svc().list_roles():
                self.target.addItem(r["name"], r["id"])
        elif self.ctx.session.can("users.manage"):
            for u in self.svc().list_users():
                self.target.addItem(u["username"], u["id"])

    def refresh(self, select_id=None):
        self.list.blockSignals(True)
        self.list.clear()
        for c in self.svc().list_collections():
            it = QListWidgetItem(f"{c['name']}  ({c['n_media']})" + ("  🔒" if c["restricted"] else ""))
            it.setData(Qt.UserRole, dict(c))
            self.list.addItem(it)
            if c["id"] == select_id:
                self.list.setCurrentItem(it)
        self.list.blockSignals(False)
        if self.list.currentItem() is None and self.list.count():
            self.list.setCurrentRow(0)
        else:
            self._load(self.list.currentItem())

    def _load(self, item, *_):
        if item is None:
            self.coll = None
            self.acl.setRowCount(0)
            return
        self.coll = item.data(Qt.UserRole)
        self.restricted.blockSignals(True)
        self.restricted.setChecked(bool(self.coll["restricted"]))
        self.restricted.blockSignals(False)
        self.entries = self.svc().acl(self.coll["id"])
        self.acl.setRowCount(len(self.entries))
        for i, e in enumerate(self.entries):
            kind = "Rôle" if e["role_id"] else "Utilisateur"
            for j, v in enumerate((kind, e["role_name"] or e["username"], ACCESS[e["level"]])):
                self.acl.setItem(i, j, QTableWidgetItem(v))

    def _restricted(self, on):
        if self.coll:
            self.svc().set_collection_restricted(self.coll["id"], on)
            self.refresh(self.coll["id"])

    def new(self):
        name, ok = QInputDialog.getText(self, "Nouvelle collection", "Nom (projet, fonds d'archives…) :")
        if ok and name.strip():
            try:
                self.refresh(self.svc().create_collection(name))
            except Exception as exc:
                show_error(self, exc)

    def rename(self):
        if not self.coll:
            return
        name, ok = QInputDialog.getText(self, "Renommer la collection", "Nouveau nom :", text=self.coll["name"])
        if ok and name.strip() and name.strip() != self.coll["name"]:
            try:
                self.svc().rename_collection(self.coll["id"], name)
            except Exception as exc:
                show_error(self, exc)
            self.refresh(self.coll["id"])

    def delete(self):
        if not self.coll:
            return
        dlg = DeleteCollectionDialog(self.coll, [c for c in self.svc().list_collections()
                                                 if c["id"] != self.coll["id"]], self)
        if dlg.exec() != QDialog.Accepted:
            return
        try:
            n = self.svc().delete_collection(self.coll["id"], dlg.target.currentData())
        except Exception as exc:
            show_error(self, exc)
            return
        QMessageBox.information(self, "Collection supprimée",
                                f"Collection « {self.coll['name']} » supprimée. {n} vidéo(s) déplacée(s) vers "
                                f"« {dlg.target.currentText()} ». Aucun fichier vidéo n'a été touché.")
        self.refresh()

    def add_acl(self):
        if not self.coll or self.target.currentData() is None:
            return
        key = "role_id" if self.kind.currentIndex() == 0 else "user_id"
        self.svc().set_acl(self.coll["id"], self.level.currentData(), **{key: self.target.currentData()})
        self.refresh(self.coll["id"])

    def remove_acl(self):
        r = self.acl.currentRow()
        if self.coll and 0 <= r < len(self.entries):
            e = self.entries[r]
            if e["role_id"]:
                self.svc().set_acl(self.coll["id"], None, role_id=e["role_id"])
            else:
                self.svc().set_acl(self.coll["id"], None, user_id=e["user_id"])
            self.refresh(self.coll["id"])


class AuditTab(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        lay = QVBoxLayout(self)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filtrer (action, utilisateur, objet)…")
        self.filter.textChanged.connect(self.refresh)
        lay.addWidget(self.filter)
        self.table = _table(["Date (UTC)", "Utilisateur", "Action", "Objet", "Détails"])
        lay.addWidget(self.table)

    def refresh(self):
        rows = AdminService(self.ctx.con, self.ctx.session).audit_entries(text=self.filter.text().strip())
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            for j, k in enumerate(("at", "username", "action", "target", "details")):
                self.table.setItem(i, j, QTableWidgetItem(str(r[k] or "")))
        self.table.resizeColumnsToContents()

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh()


class AdminView(QWidget):
    def __init__(self, ctx: AppContext):
        super().__init__()
        s = ctx.session
        tabs = QTabWidget()
        if s.can("users.manage"):
            tabs.addTab(UsersTab(ctx), "Utilisateurs")
        if s.can("roles.manage"):
            tabs.addTab(RolesTab(ctx), "Rôles et permissions")
        if s.can("collections.manage_acl"):
            tabs.addTab(CollectionsTab(ctx), "Collections et accès")
        if s.can("audit.view"):
            tabs.addTab(AuditTab(ctx), "Journal d'audit")
        QVBoxLayout(self).addWidget(tabs)

    @staticmethod
    def visible_for(session) -> bool:
        return any(session.can(p) for p in ("users.manage", "roles.manage", "collections.manage_acl", "audit.view"))

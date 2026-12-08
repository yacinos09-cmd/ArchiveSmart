"""Administration : utilisateurs, rôles, permissions, collections et ACL, journal d'audit."""
from __future__ import annotations

import sqlite3

from ..domain.permissions import ADMIN_ROLE, ALL_PERMISSIONS
from ..infra.db import Tx
from .auth_service import AuthError, Session, audit, hash_password, validate_password
from .authorization import require


class AdminService:
    def __init__(self, con: sqlite3.Connection, session: Session):
        self.con = con
        self.s = session

    # ---------- Utilisateurs ----------
    def list_users(self) -> list[sqlite3.Row]:
        require(self.s, "users.manage")
        return self.con.execute(
            """SELECT u.id, u.username, u.display_name, u.active, u.role_id, r.name AS role_name,
                      u.last_login_at, u.locked_until
               FROM users u JOIN roles r ON r.id=u.role_id ORDER BY u.username COLLATE NOCASE""").fetchall()

    def create_user(self, username: str, password: str, role_id: int, display_name: str = "",
                    must_change: bool = True) -> int:
        require(self.s, "users.manage")
        username = username.strip()
        if not username:
            raise AuthError("Identifiant obligatoire.")
        validate_password(password)
        self._check_role_assignable(role_id)
        try:
            with Tx(self.con):
                cur = self.con.execute(
                    "INSERT INTO users(username, display_name, password_hash, role_id, must_change_pw) "
                    "VALUES (?,?,?,?,?)",
                    (username, display_name or username, hash_password(password), role_id, int(must_change)))
                audit(self.con, self.s, "user.created", username, f"role_id={role_id}")
        except sqlite3.IntegrityError:
            raise AuthError("Cet identifiant existe déjà.") from None
        return cur.lastrowid

    def update_user(self, user_id: int, *, role_id: int | None = None, active: bool | None = None,
                    display_name: str | None = None) -> None:
        require(self.s, "users.manage")
        if role_id is not None:
            self._check_role_assignable(role_id)
        with Tx(self.con):
            before = self.con.execute("SELECT username, role_id, active FROM users WHERE id=?", (user_id,)).fetchone()
            if before is None:
                raise AuthError("Utilisateur introuvable.")
            if role_id is not None:
                self.con.execute("UPDATE users SET role_id=? WHERE id=?", (role_id, user_id))
            if active is not None:
                self.con.execute("UPDATE users SET active=? WHERE id=?", (int(active), user_id))
            if display_name is not None:
                self.con.execute("UPDATE users SET display_name=? WHERE id=?", (display_name, user_id))
            self._ensure_an_admin_remains()
            audit(self.con, self.s, "user.updated", before["username"],
                  f"role_id={role_id} active={active} display_name={display_name}")

    def reset_password(self, user_id: int, new_password: str) -> None:
        require(self.s, "users.manage")
        validate_password(new_password)
        with Tx(self.con):
            self.con.execute("UPDATE users SET password_hash=?, must_change_pw=1, failed_attempts=0, "
                             "locked_until=NULL WHERE id=?", (hash_password(new_password), user_id))
            audit(self.con, self.s, "user.password_reset", str(user_id))

    def delete_user(self, user_id: int) -> None:
        require(self.s, "users.manage")
        if user_id == self.s.user_id:
            raise AuthError("Vous ne pouvez pas supprimer votre propre compte.")
        with Tx(self.con):
            row = self.con.execute("SELECT username FROM users WHERE id=?", (user_id,)).fetchone()
            self.con.execute("UPDATE media SET added_by=NULL WHERE added_by=?", (user_id,))
            self.con.execute("DELETE FROM users WHERE id=?", (user_id,))
            self._ensure_an_admin_remains()
            audit(self.con, self.s, "user.deleted", row["username"] if row else str(user_id))

    def _check_role_assignable(self, role_id: int) -> None:
        row = self.con.execute("SELECT name FROM roles WHERE id=?", (role_id,)).fetchone()
        if row is None:
            raise AuthError("Rôle introuvable.")
        if row["name"] == ADMIN_ROLE and not self.s.is_admin:
            raise AuthError("Seul un administrateur peut attribuer le rôle Administrateur.")

    def _ensure_an_admin_remains(self) -> None:
        n = self.con.execute(
            "SELECT COUNT(*) FROM users u JOIN roles r ON r.id=u.role_id WHERE r.name=? AND u.active=1",
            (ADMIN_ROLE,)).fetchone()[0]
        if n == 0:
            raise AuthError("Il doit rester au moins un administrateur actif.")

    # ---------- Rôles ----------
    def list_roles(self) -> list[sqlite3.Row]:
        return self.con.execute(
            """SELECT r.*, (SELECT COUNT(*) FROM users u WHERE u.role_id=r.id) AS n_users
               FROM roles r ORDER BY r.is_system DESC, r.name""").fetchall()

    def role_permissions(self, role_id: int) -> set[str]:
        return {r[0] for r in self.con.execute(
            "SELECT permission FROM role_permissions WHERE role_id=?", (role_id,))}

    def create_role(self, name: str, description: str = "", default_access: str = "read",
                    permissions: set[str] | None = None) -> int:
        require(self.s, "roles.manage")
        name = name.strip()
        if not name:
            raise AuthError("Nom de rôle obligatoire.")
        try:
            with Tx(self.con):
                cur = self.con.execute("INSERT INTO roles(name, description, default_access) VALUES (?,?,?)",
                                       (name, description, default_access))
                self._write_permissions(cur.lastrowid, permissions or set())
                audit(self.con, self.s, "role.created", name)
        except sqlite3.IntegrityError:
            raise AuthError("Un rôle porte déjà ce nom.") from None
        return cur.lastrowid

    def update_role(self, role_id: int, *, permissions: set[str] | None = None, name: str | None = None,
                    description: str | None = None, default_access: str | None = None) -> None:
        require(self.s, "roles.manage")
        row = self.con.execute("SELECT name, is_system FROM roles WHERE id=?", (role_id,)).fetchone()
        if row is None:
            raise AuthError("Rôle introuvable.")
        if row["is_system"] and (permissions is not None or name is not None):
            raise AuthError("Le rôle Administrateur conserve tous les droits et son nom.")
        with Tx(self.con):
            if name is not None:
                self.con.execute("UPDATE roles SET name=? WHERE id=?", (name.strip(), role_id))
            if description is not None:
                self.con.execute("UPDATE roles SET description=? WHERE id=?", (description, role_id))
            if default_access is not None:
                self.con.execute("UPDATE roles SET default_access=? WHERE id=?", (default_access, role_id))
            if permissions is not None:
                self._write_permissions(role_id, permissions)
            audit(self.con, self.s, "role.updated", row["name"],
                  f"perms={sorted(permissions) if permissions is not None else '-'} access={default_access}")

    def delete_role(self, role_id: int) -> None:
        require(self.s, "roles.manage")
        row = self.con.execute(
            "SELECT name, is_system, (SELECT COUNT(*) FROM users WHERE role_id=roles.id) AS n FROM roles WHERE id=?",
            (role_id,)).fetchone()
        if row is None:
            return
        if row["is_system"]:
            raise AuthError("Le rôle Administrateur ne peut pas être supprimé.")
        if row["n"]:
            raise AuthError(f"{row['n']} utilisateur(s) ont encore ce rôle.")
        with Tx(self.con):
            self.con.execute("DELETE FROM roles WHERE id=?", (role_id,))
            audit(self.con, self.s, "role.deleted", row["name"])

    def _write_permissions(self, role_id: int, permissions: set[str]) -> None:
        unknown = set(permissions) - ALL_PERMISSIONS
        if unknown:
            raise AuthError(f"Permissions inconnues : {', '.join(sorted(unknown))}")
        self.con.execute("DELETE FROM role_permissions WHERE role_id=?", (role_id,))
        self.con.executemany("INSERT INTO role_permissions(role_id, permission) VALUES (?,?)",
                             [(role_id, p) for p in sorted(permissions)])

    # ---------- Collections & ACL ----------
    def list_collections(self) -> list[sqlite3.Row]:
        return self.con.execute(
            """SELECT c.*, (SELECT COUNT(*) FROM media m WHERE m.collection_id=c.id) AS n_media
               FROM collections c ORDER BY c.name""").fetchall()

    def create_collection(self, name: str, description: str = "", restricted: bool = False) -> int:
        require(self.s, "collections.manage_acl")
        try:
            with Tx(self.con):
                cur = self.con.execute("INSERT INTO collections(name, description, restricted) VALUES (?,?,?)",
                                       (name.strip(), description, int(restricted)))
                audit(self.con, self.s, "collection.created", name)
        except sqlite3.IntegrityError:
            raise AuthError("Une collection porte déjà ce nom.") from None
        return cur.lastrowid

    def rename_collection(self, collection_id: int, name: str) -> None:
        require(self.s, "collections.manage_acl")
        name = name.strip()
        if not name:
            raise AuthError("Le nom de la collection est obligatoire.")
        old = self.con.execute("SELECT name FROM collections WHERE id=?", (collection_id,)).fetchone()
        if old is None:
            raise AuthError("Collection introuvable.")
        try:
            with Tx(self.con):
                self.con.execute("UPDATE collections SET name=? WHERE id=?", (name, collection_id))
                audit(self.con, self.s, "collection.renamed", str(collection_id), f"« {old[0]} » -> « {name} »")
        except sqlite3.IntegrityError:
            raise AuthError("Une collection porte déjà ce nom.") from None

    def delete_collection(self, collection_id: int, move_to: int | None = None) -> int:
        """Supprime une collection. Ses vidéos ne sont jamais supprimées : elles passent dans `move_to`
        (ou sans collection si None). Renvoie le nombre de vidéos déplacées."""
        require(self.s, "collections.manage_acl")
        row = self.con.execute("SELECT name FROM collections WHERE id=?", (collection_id,)).fetchone()
        if row is None:
            raise AuthError("Collection introuvable.")
        if move_to == collection_id:
            raise AuthError("Choisissez une autre collection de destination.")
        if move_to is not None and not self.con.execute("SELECT 1 FROM collections WHERE id=?", (move_to,)).fetchone():
            raise AuthError("Collection de destination introuvable.")
        with Tx(self.con):
            n = self.con.execute("UPDATE media SET collection_id=? WHERE collection_id=?",
                                 (move_to, collection_id)).rowcount
            self.con.execute("UPDATE watched_folders SET collection_id=? WHERE collection_id=?",
                             (move_to, collection_id))
            self.con.execute("DELETE FROM collections WHERE id=?", (collection_id,))
            dest = self.con.execute("SELECT name FROM collections WHERE id=?", (move_to,)).fetchone() if move_to \
                else None
            audit(self.con, self.s, "collection.deleted", row[0],
                  f"{n} vidéo(s) déplacée(s) vers « {dest[0] if dest else 'aucune collection'} »")
        return n

    def set_collection_restricted(self, collection_id: int, restricted: bool) -> None:
        require(self.s, "collections.manage_acl")
        with Tx(self.con):
            self.con.execute("UPDATE collections SET restricted=? WHERE id=?", (int(restricted), collection_id))
            audit(self.con, self.s, "collection.restricted", str(collection_id), str(restricted))

    def acl(self, collection_id: int) -> list[sqlite3.Row]:
        return self.con.execute(
            """SELECT a.*, r.name AS role_name, u.username
               FROM collection_acl a LEFT JOIN roles r ON r.id=a.role_id LEFT JOIN users u ON u.id=a.user_id
               WHERE a.collection_id=?""", (collection_id,)).fetchall()

    def set_acl(self, collection_id: int, level: str | None, *, role_id: int | None = None,
                user_id: int | None = None) -> None:
        """level=None supprime l'entrée (retour au comportement par défaut du rôle)."""
        require(self.s, "collections.manage_acl")
        if (role_id is None) == (user_id is None):
            raise ValueError("Indiquer un rôle OU un utilisateur.")
        col, val = ("role_id", role_id) if role_id is not None else ("user_id", user_id)
        with Tx(self.con):
            self.con.execute(f"DELETE FROM collection_acl WHERE collection_id=? AND {col}=?", (collection_id, val))
            if level is not None:
                self.con.execute(f"INSERT INTO collection_acl(collection_id, {col}, level) VALUES (?,?,?)",
                                 (collection_id, val, level))
            audit(self.con, self.s, "acl.set", str(collection_id), f"{col}={val} level={level}")

    # ---------- Audit ----------
    def audit_entries(self, limit: int = 500, text: str = "") -> list[sqlite3.Row]:
        require(self.s, "audit.view")
        like = f"%{text}%"
        return self.con.execute(
            """SELECT * FROM audit_log
               WHERE (?='' OR action LIKE ? OR IFNULL(username,'') LIKE ? OR IFNULL(target,'') LIKE ?)
               ORDER BY id DESC LIMIT ?""", (text, like, like, like, limit)).fetchall()

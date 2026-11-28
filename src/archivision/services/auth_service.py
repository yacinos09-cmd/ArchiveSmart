"""Authentification locale (Argon2id), verrouillage, rôles par défaut, journal d'audit."""
from __future__ import annotations

import secrets
import sqlite3
import time
from dataclasses import dataclass, field

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from ..domain.permissions import ADMIN_ROLE, DEFAULT_ACCESS, DEFAULT_ROLES
from ..infra.db import Tx

MAX_FAILED = 5
LOCK_SECONDS = 15 * 60
MIN_PASSWORD_LEN = 8

_ph = PasswordHasher()  # Argon2id, paramètres recommandés par argon2-cffi


class AuthError(Exception):
    """Message affichable à l'utilisateur."""


@dataclass
class Session:
    user_id: int
    username: str
    display_name: str
    role_id: int
    role_name: str
    permissions: frozenset[str] = field(default_factory=frozenset)
    must_change_pw: bool = False

    @property
    def is_admin(self) -> bool:
        return self.role_name == ADMIN_ROLE

    def can(self, permission: str) -> bool:
        return self.is_admin or permission in self.permissions


def audit(con: sqlite3.Connection, session: Session | None, action: str,
          target: str | None = None, details: str | None = None) -> None:
    con.execute(
        "INSERT INTO audit_log(user_id, username, action, target, details) VALUES (?,?,?,?,?)",
        (session.user_id if session else None, session.username if session else None, action, target, details),
    )


def validate_password(pw: str) -> None:
    if len(pw) < MIN_PASSWORD_LEN:
        raise AuthError(f"Le mot de passe doit contenir au moins {MIN_PASSWORD_LEN} caractères.")
    if pw.isdigit() or pw.isalpha():
        raise AuthError("Le mot de passe doit mélanger lettres et chiffres ou symboles.")


def seed_roles(con: sqlite3.Connection) -> None:
    """Crée les rôles par défaut s'ils n'existent pas (idempotent)."""
    with Tx(con):
        for name, (desc, perms) in DEFAULT_ROLES.items():
            row = con.execute("SELECT id FROM roles WHERE name=?", (name,)).fetchone()
            if row:
                continue
            cur = con.execute(
                "INSERT INTO roles(name, description, is_system, default_access) VALUES (?,?,?,?)",
                (name, desc, 1 if name == ADMIN_ROLE else 0, DEFAULT_ACCESS.get(name, "read")),
            )
            con.executemany(
                "INSERT INTO role_permissions(role_id, permission) VALUES (?,?)",
                [(cur.lastrowid, p) for p in sorted(perms)],
            )


def needs_first_admin(con: sqlite3.Connection) -> bool:
    return con.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0


def create_first_admin(con: sqlite3.Connection, username: str, password: str, display_name: str = "") -> str:
    """Crée le premier administrateur ; renvoie un code de récupération à afficher une seule fois."""
    if not needs_first_admin(con):
        raise AuthError("Un administrateur existe déjà.")
    username = username.strip()
    if not username:
        raise AuthError("Identifiant obligatoire.")
    validate_password(password)
    seed_roles(con)
    admin_role = con.execute("SELECT id FROM roles WHERE name=?", (ADMIN_ROLE,)).fetchone()[0]
    recovery = "-".join(secrets.token_hex(2).upper() for _ in range(4))
    with Tx(con):
        con.execute(
            "INSERT INTO users(username, display_name, password_hash, role_id) VALUES (?,?,?,?)",
            (username, display_name or username, _ph.hash(password), admin_role),
        )
        con.execute("INSERT OR REPLACE INTO kv(key, value) VALUES ('recovery_hash', ?)", (_ph.hash(recovery),))
        audit(con, None, "admin.first_created", username)
    return recovery


def _load_session(con: sqlite3.Connection, user_id: int) -> Session:
    row = con.execute(
        """SELECT u.id, u.username, u.display_name, u.role_id, u.must_change_pw, r.name AS role_name
           FROM users u JOIN roles r ON r.id = u.role_id WHERE u.id=?""",
        (user_id,),
    ).fetchone()
    perms = frozenset(
        r[0] for r in con.execute("SELECT permission FROM role_permissions WHERE role_id=?", (row["role_id"],))
    )
    return Session(row["id"], row["username"], row["display_name"] or row["username"], row["role_id"],
                   row["role_name"], perms, bool(row["must_change_pw"]))


def login(con: sqlite3.Connection, username: str, password: str, now: float | None = None) -> Session:
    now = time.time() if now is None else now
    row = con.execute(
        "SELECT id, password_hash, active, failed_attempts, locked_until FROM users WHERE username=?",
        (username.strip(),),
    ).fetchone()
    generic = AuthError("Identifiant ou mot de passe incorrect.")
    if row is None:
        _ph.hash(password)  # temps de réponse similaire, ne révèle pas l'existence du compte
        raise generic
    if not row["active"]:
        raise AuthError("Ce compte est désactivé. Contactez un administrateur.")
    if row["locked_until"] and row["locked_until"] > now:
        minutes = int((row["locked_until"] - now) // 60) + 1
        raise AuthError(f"Compte verrouillé après trop d'échecs. Réessayez dans {minutes} min.")
    try:
        _ph.verify(row["password_hash"], password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        attempts = row["failed_attempts"] + 1
        locked = now + LOCK_SECONDS if attempts >= MAX_FAILED else None
        with Tx(con):
            con.execute("UPDATE users SET failed_attempts=?, locked_until=? WHERE id=?",
                        (0 if locked else attempts, locked, row["id"]))
            con.execute("INSERT INTO audit_log(user_id, username, action) VALUES (?,?,?)",
                        (row["id"], username, "login.failed" + (".locked" if locked else "")))
        raise generic
    with Tx(con):
        if _ph.check_needs_rehash(row["password_hash"]):
            con.execute("UPDATE users SET password_hash=? WHERE id=?", (_ph.hash(password), row["id"]))
        con.execute("UPDATE users SET failed_attempts=0, locked_until=NULL, last_login_at=datetime('now') "
                    "WHERE id=?", (row["id"],))
        session = _load_session(con, row["id"])
        audit(con, session, "login.ok")
    return session


def change_password(con: sqlite3.Connection, session: Session, old: str, new: str) -> None:
    row = con.execute("SELECT password_hash FROM users WHERE id=?", (session.user_id,)).fetchone()
    try:
        _ph.verify(row["password_hash"], old)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        raise AuthError("Mot de passe actuel incorrect.") from None
    validate_password(new)
    with Tx(con):
        con.execute("UPDATE users SET password_hash=?, must_change_pw=0 WHERE id=?",
                    (_ph.hash(new), session.user_id))
        audit(con, session, "password.changed")
    session.must_change_pw = False


def reset_admin_with_recovery(con: sqlite3.Connection, recovery_code: str, username: str, new_password: str) -> None:
    """Réinitialise le mot de passe d'un administrateur avec le code affiché au premier lancement."""
    row = con.execute("SELECT value FROM kv WHERE key='recovery_hash'").fetchone()
    try:
        if not row:
            raise VerifyMismatchError
        _ph.verify(row[0], recovery_code.strip().upper())
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        raise AuthError("Code de récupération invalide.") from None
    validate_password(new_password)
    user = con.execute(
        "SELECT u.id FROM users u JOIN roles r ON r.id=u.role_id WHERE u.username=? AND r.name=?",
        (username, ADMIN_ROLE)).fetchone()
    if not user:
        raise AuthError("Aucun administrateur avec cet identifiant.")
    with Tx(con):
        con.execute("UPDATE users SET password_hash=?, failed_attempts=0, locked_until=NULL, active=1 "
                    "WHERE id=?", (_ph.hash(new_password), user[0]))
        con.execute("INSERT INTO audit_log(user_id, username, action) VALUES (?,?,?)",
                    (user[0], username, "admin.recovered"))


def hash_password(pw: str) -> str:
    return _ph.hash(pw)

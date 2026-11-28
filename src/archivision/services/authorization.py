"""Contrôle d'accès : permissions de rôle + ACL par collection, appliqués dans le SQL."""
from __future__ import annotations

import sqlite3

from .auth_service import Session


class PermissionDenied(Exception):
    def __init__(self, permission: str):
        super().__init__(f"Action non autorisée ({permission}).")
        self.permission = permission


def require(session: Session, permission: str) -> None:
    if not session.can(permission):
        raise PermissionDenied(permission)


def _role_default(con: sqlite3.Connection, session: Session) -> str:
    row = con.execute("SELECT default_access FROM roles WHERE id=?", (session.role_id,)).fetchone()
    return row[0] if row else "none"


def access_level_sql(con: sqlite3.Connection, session: Session, alias: str = "m") -> tuple[str, tuple]:
    """Expression SQL donnant le niveau d'accès ('none'|'read'|'write') à la vidéo `alias`."""
    if session.is_admin:
        return "'write'", ()
    default = _role_default(con, session)
    expr = f"""(CASE WHEN {alias}.collection_id IS NULL THEN ?
       ELSE COALESCE(
         (SELECT a.level FROM collection_acl a WHERE a.collection_id={alias}.collection_id AND a.user_id=?),
         (SELECT a.level FROM collection_acl a WHERE a.collection_id={alias}.collection_id AND a.role_id=?),
         (SELECT CASE WHEN c.restricted THEN 'none' ELSE ? END FROM collections c WHERE c.id={alias}.collection_id),
         ?)
       END)"""
    return expr, (default, session.user_id, session.role_id, default, default)


def visible_media_sql(con: sqlite3.Connection, session: Session, alias: str = "m") -> tuple[str, tuple]:
    """Clause WHERE à ajouter à toute requête sur `media` : filtre les vidéos que l'utilisateur ne peut pas voir."""
    if session.is_admin:
        return "1=1", ()
    level, params = access_level_sql(con, session, alias)
    clause = f"{level} <> 'none'"
    if not session.can("media.view_sensitive"):
        clause += f" AND {alias}.sensitive = 0"
    return clause, params


def can_write_media(con: sqlite3.Connection, session: Session, media_id: int) -> bool:
    if not session.can("meta.edit"):
        return False
    level, params = access_level_sql(con, session, "m")
    row = con.execute(f"SELECT {level} FROM media m WHERE m.id=?", (*params, media_id)).fetchone()
    return bool(row) and row[0] == "write"


def require_media_visible(con: sqlite3.Connection, session: Session, media_id: int) -> None:
    clause, params = visible_media_sql(con, session, "m")
    row = con.execute(f"SELECT 1 FROM media m WHERE m.id=? AND {clause}", (media_id, *params)).fetchone()
    if not row:
        raise PermissionDenied("media.access")

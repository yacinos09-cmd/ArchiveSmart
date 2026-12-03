"""Connexion SQLite (WAL) et migrations."""
from __future__ import annotations

import sqlite3
from importlib import resources
from pathlib import Path

MIGRATIONS_PACKAGE = "archivision.infra.migrations"


def connect(path: str | Path, *, load_vec: bool = False) -> sqlite3.Connection:
    con = sqlite3.connect(str(path), timeout=30, isolation_level=None)  # autocommit ; transactions explicites
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    if str(path) != ":memory:":
        from ..config import share_path

        p = Path(path)
        share_path(*[q for q in (p, Path(f"{p}-wal"), Path(f"{p}-shm")) if q.exists()])
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA synchronous=NORMAL")
    con.execute("PRAGMA busy_timeout=30000")
    if load_vec:
        try:
            import sqlite_vec  # phase 2 (recherche visuelle)

            con.enable_load_extension(True)
            sqlite_vec.load(con)
            con.enable_load_extension(False)
        except (ImportError, AttributeError, sqlite3.OperationalError):
            pass
    return con


class Tx:
    """Transaction explicite : `with Tx(con): ...` -> COMMIT ou ROLLBACK."""

    def __init__(self, con: sqlite3.Connection):
        self.con = con

    def __enter__(self):
        self.con.execute("BEGIN IMMEDIATE")
        return self.con

    def __exit__(self, exc_type, exc, tb):
        self.con.execute("ROLLBACK" if exc_type else "COMMIT")
        return False


def _migration_files() -> list[tuple[int, str, str]]:
    out = []
    try:
        entries = list(resources.files(MIGRATIONS_PACKAGE).iterdir())
    except (OSError, TypeError, ModuleNotFoundError):
        entries = []
    if not any(e.name.endswith(".sql") for e in entries):      # repli (exécutable figé)
        entries = list((Path(__file__).resolve().parent / "migrations").glob("*.sql"))
    for entry in entries:
        name = entry.name
        if name.endswith(".sql") and name[:4].isdigit():
            out.append((int(name[:4]), name, entry.read_text(encoding="utf-8")))
    return sorted(out)


def current_version(con: sqlite3.Connection) -> int:
    return con.execute("PRAGMA user_version").fetchone()[0]


def migrate(con: sqlite3.Connection) -> int:
    version = current_version(con)
    for num, _name, sql in _migration_files():
        if num > version:
            con.executescript("BEGIN;\n" + sql + f"\nPRAGMA user_version={num};\nCOMMIT;")
            version = num
    return version

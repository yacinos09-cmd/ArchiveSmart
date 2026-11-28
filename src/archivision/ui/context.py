from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from ..indexing.supervisor import IndexerProcess
from ..infra.db import connect
from ..services.auth_service import Session


@dataclass
class AppContext:
    db_file: Path
    con: sqlite3.Connection
    session: Session
    indexer: IndexerProcess

    def new_connection(self) -> sqlite3.Connection:
        """Connexion dédiée pour un fil de travail (une connexion SQLite par thread)."""
        return connect(self.db_file)

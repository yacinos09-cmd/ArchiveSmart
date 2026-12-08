-- Dossiers suivis : les dossiers importés (disque local, externe ou partage réseau) sont revérifiés à l'ouverture
-- du logiciel, qui propose d'indexer les nouvelles vidéos.
CREATE TABLE watched_folders (
  id            INTEGER PRIMARY KEY,
  volume_id     INTEGER NOT NULL REFERENCES volumes(id),
  rel_path      TEXT NOT NULL,                 -- dossier relatif à la racine du volume ('' = racine)
  display_path  TEXT NOT NULL,                 -- chemin affiché (D:\Archives, \\192.168.1.20\Archives…)
  collection_id INTEGER REFERENCES collections(id) ON DELETE SET NULL,
  meta          TEXT NOT NULL DEFAULT '{}',    -- JSON : projet, lieu appliqués aux nouvelles vidéos
  options       TEXT NOT NULL DEFAULT '{}',    -- JSON : analyses optionnelles cochées à l'import
  added_by      INTEGER REFERENCES users(id) ON DELETE SET NULL,
  added_at      TEXT NOT NULL DEFAULT (datetime('now')),
  last_scan     TEXT,
  UNIQUE (volume_id, rel_path)
);

-- Fichiers à ne pas reproposer : ignorés par l'utilisateur, retirés de la bibliothèque, ou copies déjà connues
CREATE TABLE folder_skipped (
  volume_id  INTEGER NOT NULL REFERENCES volumes(id) ON DELETE CASCADE,
  rel_path   TEXT NOT NULL,
  reason     TEXT NOT NULL,                    -- ignored | removed | duplicate
  at         TEXT NOT NULL DEFAULT (datetime('now')),
  PRIMARY KEY (volume_id, rel_path)
);

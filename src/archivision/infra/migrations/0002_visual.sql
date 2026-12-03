-- ArchiVision : phase 2 — analyse des images (scènes, objets, lieux) et personnalités (visages)

ALTER TABLE media ADD COLUMN analyze_scenes INTEGER NOT NULL DEFAULT 0;   -- option cochée à l'import
ALTER TABLE media ADD COLUMN analyze_faces  INTEGER NOT NULL DEFAULT 0;

-- Vecteurs SigLIP 2 des images échantillonnées (float16), pour la recherche « voir: … »
CREATE TABLE frame_vectors (
  id       INTEGER PRIMARY KEY,
  media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
  ts_ms    INTEGER NOT NULL,
  model    TEXT NOT NULL,
  vec      BLOB NOT NULL
);
CREATE INDEX ix_frame_vectors_media ON frame_vectors(media_id, ts_ms);

-- Visages détectés (YuNet) et leur signature (SFace, 128 float32)
CREATE TABLE faces (
  id       INTEGER PRIMARY KEY,
  media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
  ts_ms    INTEGER NOT NULL,
  x REAL NOT NULL, y REAL NOT NULL, w REAL NOT NULL, h REAL NOT NULL,   -- boîte normalisée 0..1
  score    REAL,
  vec      BLOB NOT NULL
);
CREATE INDEX ix_faces_media ON faces(media_id, ts_ms);

-- Personnalités recherchées, avec leurs photos de référence
CREATE TABLE persons (
  id          INTEGER PRIMARY KEY,
  name        TEXT NOT NULL UNIQUE COLLATE NOCASE,
  description TEXT,
  created_at  TEXT NOT NULL DEFAULT (datetime('now')),
  created_by  INTEGER REFERENCES users(id) ON DELETE SET NULL
);

CREATE TABLE person_photos (
  id        INTEGER PRIMARY KEY,
  person_id INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
  path      TEXT NOT NULL,
  vec       BLOB NOT NULL,
  added_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Nouvelles permissions pour les rôles existants (les nouvelles installations les reçoivent à la création)
INSERT OR IGNORE INTO role_permissions(role_id, permission)
  SELECT id, 'faces.search' FROM roles WHERE name IN ('Archiviste', 'Documentaliste');
INSERT OR IGNORE INTO role_permissions(role_id, permission)
  SELECT id, 'faces.manage' FROM roles WHERE name = 'Archiviste';

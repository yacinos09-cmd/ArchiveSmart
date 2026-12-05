-- ArchiVision : phase 3 — texte à l'écran (OCR), intervenants et voix, visages fréquents

ALTER TABLE media ADD COLUMN analyze_ocr    INTEGER NOT NULL DEFAULT 0;   -- option cochée à l'import
ALTER TABLE media ADD COLUMN analyze_voices INTEGER NOT NULL DEFAULT 0;

-- Texte lu à l'écran (bandeaux, titres, panneaux) : une ligne de texte et sa durée d'affichage.
-- `norm` = texte en minuscules sans accents, indexé en trigrammes : retrouve « ministre » même si la lecture
-- a collé les mots (« ministredelasante ») ou mal lu un caractère ailleurs dans la ligne.
CREATE TABLE screen_text (
  id       INTEGER PRIMARY KEY,
  media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
  start_ms INTEGER NOT NULL,
  end_ms   INTEGER NOT NULL,
  text     TEXT NOT NULL,
  norm     TEXT NOT NULL,
  x REAL, y REAL, w REAL, h REAL,          -- position normalisée 0..1 (bandeau en bas, titre en haut…)
  score    REAL
);
CREATE INDEX ix_screen_text_media ON screen_text(media_id, start_ms);

CREATE VIRTUAL TABLE fts_screen USING fts5(
  norm,
  content='screen_text',
  content_rowid='id',
  tokenize='trigram'
);
CREATE TRIGGER st_ai AFTER INSERT ON screen_text BEGIN
  INSERT INTO fts_screen(rowid, norm) VALUES (new.id, new.norm);
END;
CREATE TRIGGER st_ad AFTER DELETE ON screen_text BEGIN
  INSERT INTO fts_screen(fts_screen, rowid, norm) VALUES ('delete', old.id, old.norm);
END;

-- Signature vocale de chaque passage transcrit et numéro d'intervenant dans la vidéo (1, 2, 3…)
CREATE TABLE segment_voices (
  segment_id INTEGER PRIMARY KEY REFERENCES transcript_segments(id) ON DELETE CASCADE,
  media_id   INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
  speaker    INTEGER,
  vec        BLOB NOT NULL
);
CREATE INDEX ix_segment_voices_media ON segment_voices(media_id);

-- Échantillons de voix des personnalités (en plus de leurs photos)
CREATE TABLE person_voices (
  id        INTEGER PRIMARY KEY,
  person_id INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
  label     TEXT NOT NULL,                 -- origine : nom de fichier ou « vidéo — 00:12:05 »
  vec       BLOB NOT NULL,
  added_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Visages fréquents non identifiés (recalculés à la demande) et groupes écartés par l'utilisateur
CREATE TABLE face_clusters (
  id          INTEGER PRIMARY KEY,
  centroid    BLOB NOT NULL,
  n_faces     INTEGER NOT NULL,
  n_videos    INTEGER NOT NULL,
  first_seen  INTEGER,                     -- media_id de la première apparition
  created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE face_cluster_members (
  cluster_id INTEGER NOT NULL REFERENCES face_clusters(id) ON DELETE CASCADE,
  face_id    INTEGER NOT NULL REFERENCES faces(id) ON DELETE CASCADE,
  sim        REAL,
  PRIMARY KEY (cluster_id, face_id)
);
CREATE TABLE face_ignored (
  id         INTEGER PRIMARY KEY,
  vec        BLOB NOT NULL,
  ignored_at TEXT NOT NULL DEFAULT (datetime('now'))
);

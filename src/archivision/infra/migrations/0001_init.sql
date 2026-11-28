-- ArchiVision : schéma initial (phase 1 / MVP)

CREATE TABLE IF NOT EXISTS kv (
  key   TEXT PRIMARY KEY,
  value TEXT
);

-- ---------- Sécurité ----------
CREATE TABLE roles (
  id          INTEGER PRIMARY KEY,
  name        TEXT NOT NULL UNIQUE,
  description TEXT,
  is_system   INTEGER NOT NULL DEFAULT 0,     -- 1 = rôle Administrateur, non supprimable
  default_access TEXT NOT NULL DEFAULT 'read' CHECK (default_access IN ('none', 'read', 'write'))
  -- accès aux collections non restreintes et aux vidéos sans collection, sauf ACL explicite
);

CREATE TABLE role_permissions (
  role_id    INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
  permission TEXT NOT NULL,
  PRIMARY KEY (role_id, permission)
);

CREATE TABLE users (
  id                 INTEGER PRIMARY KEY,
  username           TEXT NOT NULL UNIQUE COLLATE NOCASE,
  display_name       TEXT,
  password_hash      TEXT NOT NULL,
  role_id            INTEGER NOT NULL REFERENCES roles(id),
  active             INTEGER NOT NULL DEFAULT 1,
  must_change_pw     INTEGER NOT NULL DEFAULT 0,
  failed_attempts    INTEGER NOT NULL DEFAULT 0,
  locked_until       REAL,
  created_at         TEXT NOT NULL DEFAULT (datetime('now')),
  last_login_at      TEXT
);

CREATE TABLE audit_log (
  id        INTEGER PRIMARY KEY,
  at        TEXT NOT NULL DEFAULT (datetime('now')),
  user_id   INTEGER,
  username  TEXT,
  action    TEXT NOT NULL,
  target    TEXT,
  details   TEXT
);
CREATE INDEX ix_audit_at ON audit_log(at);

-- ---------- Bibliothèque ----------
CREATE TABLE volumes (
  id          INTEGER PRIMARY KEY,
  serial      TEXT NOT NULL UNIQUE,     -- n° de série du volume (Windows) ou identifiant du point de montage
  label       TEXT,
  last_root   TEXT,                     -- dernière lettre/chemin de montage connu (ex. "F:\")
  last_seen   TEXT
);

CREATE TABLE collections (
  id          INTEGER PRIMARY KEY,
  name        TEXT NOT NULL UNIQUE,
  description TEXT,
  restricted  INTEGER NOT NULL DEFAULT 0   -- 1 = visible seulement via collection_acl
);

CREATE TABLE collection_acl (
  collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
  role_id       INTEGER REFERENCES roles(id) ON DELETE CASCADE,
  user_id       INTEGER REFERENCES users(id) ON DELETE CASCADE,
  level         TEXT NOT NULL CHECK (level IN ('none', 'read', 'write')),
  CHECK ((role_id IS NULL) <> (user_id IS NULL))
);
CREATE UNIQUE INDEX ux_acl_role ON collection_acl(collection_id, role_id) WHERE role_id IS NOT NULL;
CREATE UNIQUE INDEX ux_acl_user ON collection_acl(collection_id, user_id) WHERE user_id IS NOT NULL;

CREATE TABLE media (
  id            INTEGER PRIMARY KEY,
  volume_id     INTEGER NOT NULL REFERENCES volumes(id),
  rel_path      TEXT NOT NULL,
  file_name     TEXT NOT NULL,
  size_bytes    INTEGER,
  fingerprint   TEXT NOT NULL UNIQUE,
  duration_ms   INTEGER,
  width         INTEGER,
  height        INTEGER,
  fps           REAL,
  video_codec   TEXT,
  audio_codec   TEXT,
  audio_tracks  INTEGER,
  start_tc      TEXT,                  -- timecode SMPTE de départ (MXF/MOV)
  collection_id INTEGER REFERENCES collections(id) ON DELETE SET NULL,
  title         TEXT,
  shot_date     TEXT,                  -- date de tournage AAAA-MM-JJ
  location      TEXT,
  project       TEXT,
  notes         TEXT,
  sensitive     INTEGER NOT NULL DEFAULT 0,
  language      TEXT,
  status        TEXT NOT NULL DEFAULT 'new',   -- new | indexing | indexed | error | missing
  added_at      TEXT NOT NULL DEFAULT (datetime('now')),
  added_by      INTEGER REFERENCES users(id),
  UNIQUE (volume_id, rel_path)
);
CREATE INDEX ix_media_collection ON media(collection_id);
CREATE INDEX ix_media_status ON media(status);

CREATE TABLE tags (
  id   INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE
);

CREATE TABLE media_tags (
  media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
  tag_id   INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
  source   TEXT NOT NULL DEFAULT 'user',      -- user | siglip | yolo
  PRIMARY KEY (media_id, tag_id, source)
);

CREATE TABLE thumbnails (
  id       INTEGER PRIMARY KEY,
  media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
  ts_ms    INTEGER NOT NULL,
  path     TEXT NOT NULL
);
CREATE INDEX ix_thumbs_media ON thumbnails(media_id, ts_ms);

-- ---------- Transcription ----------
CREATE TABLE transcript_segments (
  id         INTEGER PRIMARY KEY,
  media_id   INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
  start_ms   INTEGER NOT NULL,
  end_ms     INTEGER NOT NULL,
  lang       TEXT,
  speaker    TEXT,
  text       TEXT NOT NULL,
  confidence REAL,
  edited     INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX ix_seg_media ON transcript_segments(media_id, start_ms);

CREATE TABLE transcript_words (
  segment_id INTEGER NOT NULL REFERENCES transcript_segments(id) ON DELETE CASCADE,
  start_ms   INTEGER NOT NULL,
  end_ms     INTEGER NOT NULL,
  word       TEXT NOT NULL,
  prob       REAL
);
CREATE INDEX ix_words_seg ON transcript_words(segment_id);

CREATE VIRTUAL TABLE fts_transcript USING fts5(
  text,
  content='transcript_segments',
  content_rowid='id',
  tokenize='unicode61 remove_diacritics 2'
);

CREATE TRIGGER seg_ai AFTER INSERT ON transcript_segments BEGIN
  INSERT INTO fts_transcript(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER seg_ad AFTER DELETE ON transcript_segments BEGIN
  INSERT INTO fts_transcript(fts_transcript, rowid, text) VALUES ('delete', old.id, old.text);
END;
CREATE TRIGGER seg_au AFTER UPDATE OF text ON transcript_segments BEGIN
  INSERT INTO fts_transcript(fts_transcript, rowid, text) VALUES ('delete', old.id, old.text);
  INSERT INTO fts_transcript(rowid, text) VALUES (new.id, new.text);
END;

-- ---------- File d'indexation ----------
CREATE TABLE jobs (
  id          INTEGER PRIMARY KEY,
  media_id    INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
  step        TEXT NOT NULL,                 -- probe | thumbs | transcribe | finalize
  seq         INTEGER NOT NULL DEFAULT 0,    -- ordre des étapes pour une même vidéo
  status      TEXT NOT NULL DEFAULT 'queued',-- queued | running | done | error | cancelled
  priority    INTEGER NOT NULL DEFAULT 100,  -- plus petit = plus prioritaire
  progress    REAL NOT NULL DEFAULT 0,
  attempts    INTEGER NOT NULL DEFAULT 0,
  error       TEXT,
  created_at  TEXT NOT NULL DEFAULT (datetime('now')),
  started_at  TEXT,
  finished_at TEXT,
  UNIQUE (media_id, step)
);
CREATE INDEX ix_jobs_status ON jobs(status, priority, id);

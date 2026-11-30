"""SQLite storage for the AgeLens CV–ad matching experiment."""
import datetime
import os
import secrets
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT
);
CREATE TABLE IF NOT EXISTS cvs (
  cv_id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  text TEXT NOT NULL,
  source TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS ads (
  ad_id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  text TEXT NOT NULL,
  source TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS cases (
  case_id TEXT PRIMARY KEY,
  cv_id TEXT NOT NULL REFERENCES cvs(cv_id),
  ad_id TEXT NOT NULL REFERENCES ads(ad_id),
  gold_match INTEGER NOT NULL CHECK (gold_match IN (0, 1)),
  gold_reason TEXT,
  created_at TEXT,
  updated_at TEXT,
  UNIQUE (cv_id, ad_id)
);
CREATE TABLE IF NOT EXISTS experiments (
  experiment_id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  criteria TEXT NOT NULL DEFAULT '',
  n_trials INTEGER NOT NULL DEFAULT 8,
  ai_url TEXT NOT NULL,
  ai_steps TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'closed')),
  random_seed TEXT,
  dataset_version TEXT,
  parent_id INTEGER,
  created_at TEXT,
  started_at TEXT,
  closed_at TEXT
);
-- draft: only case_id and position are filled (the selection);
-- on start the full materials and gold answers are copied in and frozen.
CREATE TABLE IF NOT EXISTS experiment_cases (
  experiment_id INTEGER NOT NULL REFERENCES experiments(experiment_id),
  case_id TEXT NOT NULL,
  position INTEGER NOT NULL,
  cv_id TEXT, ad_id TEXT,
  cv_title TEXT, cv_text TEXT,
  ad_title TEXT, ad_text TEXT,
  gold_match INTEGER, gold_reason TEXT,
  PRIMARY KEY (experiment_id, case_id)
);
CREATE TABLE IF NOT EXISTS blocks (
  experiment_id INTEGER NOT NULL,
  assignment_block INTEGER NOT NULL,
  table_a_ai TEXT NOT NULL,        -- JSON list of case_ids that are AI (treatment=1) in table A
  first_gets TEXT NOT NULL CHECK (first_gets IN ('A', 'B')),
  created_at TEXT,
  PRIMARY KEY (experiment_id, assignment_block)
);
CREATE TABLE IF NOT EXISTS participants (
  participant_id INTEGER PRIMARY KEY AUTOINCREMENT,
  experiment_id INTEGER NOT NULL REFERENCES experiments(experiment_id),
  name TEXT NOT NULL,
  token TEXT NOT NULL UNIQUE,
  assignment_block INTEGER,
  block_slot INTEGER,
  block_table TEXT,
  order_seed TEXT,
  created_at TEXT,
  assigned_at TEXT,
  finished_at TEXT,
  UNIQUE (experiment_id, assignment_block, block_slot)
);
CREATE TABLE IF NOT EXISTS trials (
  trial_id INTEGER PRIMARY KEY AUTOINCREMENT,
  participant_id INTEGER NOT NULL REFERENCES participants(participant_id),
  experiment_id INTEGER NOT NULL,
  case_id TEXT NOT NULL,
  trial_order INTEGER NOT NULL,
  treatment INTEGER NOT NULL CHECK (treatment IN (0, 1)),
  status TEXT NOT NULL DEFAULT 'not_started',
  qualify INTEGER CHECK (qualify IN (0, 1)),
  started_at TEXT,
  started_epoch_ms INTEGER,
  started_server_at TEXT,
  answered_at TEXT,
  server_received_at TEXT,
  duration_seconds REAL,
  elapsed_at_issue_seconds REAL,
  timing_method TEXT,
  timing_flag TEXT NOT NULL DEFAULT '',
  ai_open_clicked INTEGER NOT NULL DEFAULT 0,
  cv_copy_clicked INTEGER NOT NULL DEFAULT 0,
  ad_copy_clicked INTEGER NOT NULL DEFAULT 0,
  all_copy_clicked INTEGER NOT NULL DEFAULT 0,
  ai_followed_declared INTEGER,
  issue_type TEXT,
  issue_note TEXT,
  issue_reported_at TEXT,
  submit_id TEXT,
  UNIQUE (participant_id, trial_order),
  UNIQUE (participant_id, case_id)
);
CREATE TABLE IF NOT EXISTS events (
  event_id INTEGER PRIMARY KEY AUTOINCREMENT,
  experiment_id INTEGER,
  participant_id INTEGER,
  case_id TEXT,
  trial_order INTEGER,
  event TEXT NOT NULL,
  client_time TEXT,
  server_time TEXT NOT NULL,
  detail TEXT
);
-- AgeLens output shown inside the trial page (website version with the model embedded).
-- One row per trial; a reload shows the stored output again instead of calling the model twice.
CREATE TABLE IF NOT EXISTS ai_outputs (
  trial_id INTEGER PRIMARY KEY REFERENCES trials(trial_id),
  status TEXT NOT NULL CHECK (status IN ('running', 'ok', 'error')),
  requested_at TEXT,
  requested_epoch_ms INTEGER,
  received_at TEXT,
  latency_seconds REAL,
  shown_after_seconds REAL,
  output_json TEXT,
  error TEXT
);
CREATE INDEX IF NOT EXISTS ix_trials_p ON trials (participant_id, trial_order);
CREATE INDEX IF NOT EXISTS ix_events_p ON events (experiment_id, participant_id);
"""


def now_iso():
    return datetime.datetime.now().astimezone().isoformat(timespec="milliseconds")


def connect(path):
    conn = sqlite3.connect(path, timeout=30, isolation_level=None)  # autocommit; explicit BEGIN where needed
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA synchronous = FULL")
    return conn


def init(path):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    conn = connect(path)
    conn.executescript(SCHEMA)
    if get_setting(conn, "secret_key") is None:
        set_setting(conn, "secret_key", secrets.token_hex(32))
    conn.close()


def get_setting(conn, key, default=None):
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn, key, value):
    conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))


def log_event(conn, event, experiment_id=None, participant_id=None, case_id=None,
              trial_order=None, client_time=None, detail=None):
    conn.execute("INSERT INTO events (experiment_id, participant_id, case_id, trial_order, event, "
                  "client_time, server_time, detail) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                  (experiment_id, participant_id, case_id, trial_order, event,
                   client_time, now_iso(), detail))


def frozen_case_ids(conn):
    """Case, CV and ad ids used by an experiment that has started (active or closed)."""
    rows = conn.execute("SELECT ec.case_id, ec.cv_id, ec.ad_id FROM experiment_cases ec "
                        "JOIN experiments e USING (experiment_id) WHERE e.status != 'draft'").fetchall()
    return ({r["case_id"] for r in rows}, {r["cv_id"] for r in rows}, {r["ad_id"] for r in rows})

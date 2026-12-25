#!/usr/bin/env python3
import sqlite3
import os

# Create directories
os.makedirs("./workspace/data", exist_ok=True)
os.makedirs("./workspace/reports", exist_ok=True)
os.makedirs("./models/dory2", exist_ok=True)

# Create SQLite database
db_path = "./workspace/hermes_dory_validation.db"
if os.path.exists(db_path):
    os.remove(db_path)

conn = sqlite3.connect(db_path)
c = conn.cursor()

# Enable WAL mode
c.execute("PRAGMA journal_mode=WAL")

# Create all tables
c.executescript("""
CREATE TABLE experiments (
    experiment_id TEXT PRIMARY KEY,
    operation TEXT NOT NULL,
    key_prefix TEXT NOT NULL,
    difficulty TEXT NOT NULL,
    created_at TEXT DEFAULT (datetime('now')),
    status TEXT DEFAULT 'PENDING'
);

CREATE TABLE cases (
    case_id TEXT PRIMARY KEY,
    experiment_id TEXT NOT NULL,
    test_id TEXT NOT NULL,
    input_data TEXT NOT NULL,
    expected_data TEXT NOT NULL,
    status TEXT DEFAULT 'PENDING',
    FOREIGN KEY (experiment_id) REFERENCES experiments(experiment_id)
);

CREATE TABLE runs (
    run_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL,
    experiment_id TEXT NOT NULL,
    started_at TEXT DEFAULT (datetime('now')),
    completed_at TEXT,
    status TEXT DEFAULT 'PENDING',
    output_data TEXT,
    error_message TEXT,
    FOREIGN KEY (case_id) REFERENCES cases(case_id),
    FOREIGN KEY (experiment_id) REFERENCES experiments(experiment_id)
);

CREATE TABLE attempts (
    attempt_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    experiment_id TEXT NOT NULL,
    started_at TEXT DEFAULT (datetime('now')),
    completed_at TEXT,
    status TEXT DEFAULT 'PENDING',
    output_data TEXT,
    error_message TEXT,
    UNIQUE(run_id, case_id, experiment_id),
    FOREIGN KEY (run_id) REFERENCES runs(run_id),
    FOREIGN KEY (case_id) REFERENCES cases(case_id),
    FOREIGN KEY (experiment_id) REFERENCES experiments(experiment_id)
);

CREATE TABLE evaluations (
    evaluation_id TEXT PRIMARY KEY,
    attempt_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    experiment_id TEXT NOT NULL,
    passed INTEGER DEFAULT 0,
    output_data TEXT,
    error_message TEXT,
    validated_at TEXT DEFAULT (datetime('now')),
    UNIQUE(attempt_id, case_id, experiment_id),
    FOREIGN KEY (attempt_id) REFERENCES attempts(attempt_id),
    FOREIGN KEY (case_id) REFERENCES cases(case_id),
    FOREIGN KEY (experiment_id) REFERENCES experiments(experiment_id)
);

CREATE TABLE events (
    event_id TEXT PRIMARY KEY,
    experiment_id TEXT NOT NULL,
    case_id TEXT,
    run_id TEXT,
    attempt_id TEXT,
    evaluation_id TEXT,
    event_type TEXT NOT NULL,
    event_data TEXT,
    occurred_at TEXT DEFAULT (datetime('now')),
    UNIQUE(experiment_id, case_id, run_id, attempt_id, evaluation_id),
    FOREIGN KEY (experiment_id) REFERENCES experiments(experiment_id),
    FOREIGN KEY (case_id) REFERENCES cases(case_id),
    FOREIGN KEY (run_id) REFERENCES runs(run_id),
    FOREIGN KEY (attempt_id) REFERENCES attempts(attempt_id),
    FOREIGN KEY (evaluation_id) REFERENCES evaluations(evaluation_id)
);

CREATE INDEX idx_cases_experiment ON cases(experiment_id);
CREATE INDEX idx_runs_case ON runs(case_id);
CREATE INDEX idx_attempts_run ON attempts(run_id);
CREATE INDEX idx_evaluations_attempt ON evaluations(attempt_id);
CREATE INDEX idx_events_experiment ON events(experiment_id);
""")

conn.commit()
conn.close()
print("Schema created successfully at", db_path)
print("Tables: experiments, cases, runs, attempts, evaluations, events")
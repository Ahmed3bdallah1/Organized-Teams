"""SQLite persistence. Workflow state lives here, independent of any agent session."""
import contextlib
import json
import sqlite3
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS workflows(
  id TEXT PRIMARY KEY, objective TEXT, state TEXT, config TEXT,
  final_delivery TEXT, finalize_notified INTEGER DEFAULT 0,
  created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS teams(
  workflow_id TEXT, team_id TEXT, state TEXT, leader_id TEXT, assignment TEXT,
  review_rounds INTEGER DEFAULT 0, revision_cycles INTEGER DEFAULT 0,
  revalidation TEXT DEFAULT '[]', blocked_reason TEXT, timeout_notified INTEGER DEFAULT 0,
  activated_at TEXT, updated_at TEXT,
  PRIMARY KEY(workflow_id, team_id));
CREATE TABLE IF NOT EXISTS agents(
  workflow_id TEXT, agent_id TEXT, team_id TEXT, role TEXT, specialty TEXT, model TEXT,
  token_hash TEXT, session_id TEXT, activations INTEGER DEFAULT 0, failures INTEGER DEFAULT 0,
  run_state TEXT DEFAULT 'idle', pid INTEGER, run_started_at TEXT, cost_usd REAL DEFAULT 0,
  PRIMARY KEY(workflow_id, agent_id));
CREATE TABLE IF NOT EXISTS messages(
  seq INTEGER PRIMARY KEY AUTOINCREMENT, message_id TEXT UNIQUE, workflow_id TEXT, task_id TEXT,
  sender_team TEXT, sender_role TEXT, sender_agent TEXT,
  recipient_team TEXT, recipient_role TEXT, recipient_agent TEXT,
  scope TEXT, message_type TEXT, referenced_deliverable_id TEXT, deliverable_version INTEGER,
  priority TEXT, context TEXT, evidence TEXT, requested_action TEXT, timestamp TEXT, status TEXT);
CREATE INDEX IF NOT EXISTS ix_inbox ON messages(workflow_id, recipient_agent, status);
CREATE TABLE IF NOT EXISTS deliverables(
  workflow_id TEXT, deliverable_id TEXT, team_id TEXT, version INTEGER, status TEXT,
  content TEXT, based_on TEXT, revision_reason TEXT, changed_sections TEXT, resolves_issues TEXT,
  submitted_by TEXT, created_at TEXT, decided_at TEXT, decision_notes TEXT,
  PRIMARY KEY(workflow_id, deliverable_id, version));
CREATE TABLE IF NOT EXISTS upstream_reviews(
  workflow_id TEXT, team_id TEXT, upstream_team TEXT, version INTEGER, accepted INTEGER,
  notes TEXT, reviewed_by TEXT, at TEXT,
  PRIMARY KEY(workflow_id, team_id, upstream_team, version));
CREATE TABLE IF NOT EXISTS technical_reviews(
  workflow_id TEXT, team_id TEXT, version INTEGER, decision TEXT, summary TEXT, reasons TEXT, details TEXT,
  reviewed_by TEXT, at TEXT,
  PRIMARY KEY(workflow_id, team_id, version));
CREATE TABLE IF NOT EXISTS issues(
  workflow_id TEXT, issue_id TEXT, reporter_team TEXT, targets TEXT, severity TEXT, category TEXT,
  summary TEXT, evidence TEXT, fingerprint TEXT, status TEXT, blocking INTEGER,
  pending_targets TEXT, responsible TEXT, sections TEXT, clarifications INTEGER DEFAULT 0,
  resolution TEXT, history TEXT DEFAULT '[]', created_at TEXT, updated_at TEXT,
  PRIMARY KEY(workflow_id, issue_id));
CREATE TABLE IF NOT EXISTS tasks(
  workflow_id TEXT, task_id TEXT, team_id TEXT, title TEXT, description TEXT, owner TEXT,
  status TEXT, delegations INTEGER DEFAULT 0, notes TEXT DEFAULT '[]', created_by TEXT,
  created_at TEXT, updated_at TEXT,
  PRIMARY KEY(workflow_id, task_id));
CREATE TABLE IF NOT EXISTS team_context(
  seq INTEGER PRIMARY KEY AUTOINCREMENT, workflow_id TEXT, team_id TEXT, key TEXT,
  value TEXT, author TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS proposals(
  workflow_id TEXT, team_id TEXT, topic TEXT, agent_id TEXT, content TEXT, at TEXT,
  PRIMARY KEY(workflow_id, team_id, topic, agent_id));
CREATE TABLE IF NOT EXISTS escalations(
  workflow_id TEXT, escalation_id TEXT, reason TEXT, team_id TEXT, issue_id TEXT, details TEXT,
  status TEXT, resolution TEXT, created_at TEXT, resolved_at TEXT,
  PRIMARY KEY(workflow_id, escalation_id));
CREATE TABLE IF NOT EXISTS events(
  seq INTEGER PRIMARY KEY AUTOINCREMENT, workflow_id TEXT, actor TEXT, kind TEXT, data TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS counters(
  workflow_id TEXT, name TEXT, value INTEGER, PRIMARY KEY(workflow_id, name));
"""

JSON_COLS = {
    "config", "assignment", "revalidation", "context", "evidence", "content", "based_on",
    "changed_sections", "resolves_issues", "artifacts", "targets", "pending_targets", "responsible",
    "sections", "history", "notes", "details", "data", "final_delivery", "reasons", "paths",
}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _decode(row):
    if row is None:
        return None
    out = dict(row)
    for key in JSON_COLS & out.keys():
        if isinstance(out[key], str):
            out[key] = json.loads(out[key])
    return out


class Store:
    def __init__(self, path):
        self.path = str(path)
        # No implicit transactions: tx() opens BEGIN IMMEDIATE, so agent processes can share the file.
        self.db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA busy_timeout=30000")
        self.db.executescript(SCHEMA)
        for table, column in (("deliverables", "artifacts TEXT DEFAULT '[]'"), ("tasks", "reviewer TEXT"),
                              ("issues", "details TEXT DEFAULT '{}'"), ("tasks", "reviewed_by TEXT"),
                              ("tasks", "paths TEXT DEFAULT '[]'")):
            try:  # added after the first release; existing databases get the column here
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column}")
            except sqlite3.OperationalError:
                pass
        self._depth = 0

    def close(self):
        self.db.close()

    @contextlib.contextmanager
    def tx(self):
        if self._depth:
            self._depth += 1
            try:
                yield self
            finally:
                self._depth -= 1
            return
        self.db.execute("BEGIN IMMEDIATE")
        self._depth = 1
        try:
            yield self
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        finally:
            self._depth = 0

    def run(self, sql, args=()):
        return self.db.execute(sql, [dumps(a) if isinstance(a, (dict, list)) else a for a in args])

    def one(self, sql, args=()):
        return _decode(self.run(sql, args).fetchone())

    def all(self, sql, args=()):
        return [_decode(r) for r in self.run(sql, args).fetchall()]

    def update(self, table, keys, **fields):
        if table in ("teams", "issues", "tasks", "workflows"):
            fields.setdefault("updated_at", now())
        sets = ", ".join(f"{k}=?" for k in fields)
        where = " AND ".join(f"{k}=?" for k in keys)
        self.run(f"UPDATE {table} SET {sets} WHERE {where}", [*fields.values(), *keys.values()])

    def insert(self, table, **fields):
        cols = ", ".join(fields)
        marks = ", ".join("?" for _ in fields)
        self.run(f"INSERT INTO {table}({cols}) VALUES({marks})", list(fields.values()))

    def next_id(self, wf, name, prefix):
        row = self.one("SELECT value FROM counters WHERE workflow_id=? AND name=?", (wf, name))
        value = (row["value"] if row else 0) + 1
        self.run("INSERT OR REPLACE INTO counters(workflow_id, name, value) VALUES(?,?,?)", (wf, name, value))
        return f"{prefix}-{value}"

    def event(self, wf, actor, kind, **data):
        self.insert("events", workflow_id=wf, actor=actor, kind=kind, data=data, at=now())

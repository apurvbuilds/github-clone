import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

KINDS = {"pull_request", "pull_request_updated", "issue", "issue_updated", "workflow_run", "ci_failure"}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS watches(
                    id INTEGER PRIMARY KEY, repo TEXT, kind TEXT, session TEXT, pr INTEGER,
                    task TEXT, active INTEGER DEFAULT 1, started TEXT, checked TEXT, error TEXT,
                    UNIQUE(repo,kind,session,pr));
                CREATE TABLE IF NOT EXISTS deliveries(
                    id INTEGER PRIMARY KEY, watch INTEGER REFERENCES watches(id), event_key TEXT,
                    payload TEXT, created TEXT, acknowledged TEXT, UNIQUE(watch,event_key));
            """)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def create(self, repo, kind, session, pr, task):
        repo = repo.strip().lower()
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo) or any(x in (".", "..") for x in repo.split("/")):
            raise ValueError("Use owner/repository")
        if kind not in KINDS or not session.strip() or not task.strip():
            raise ValueError("Choose a watch type, destination session, and task")
        if pr < 0 or (kind not in {"workflow_run", "ci_failure"} and pr != 0):
            raise ValueError("PR filters apply only to workflow and CI watches")
        with closing(self.connect()) as db, db:
            row = db.execute("""INSERT INTO watches(repo,kind,session,pr,task,started) VALUES(?,?,?,?,?,?)
                ON CONFLICT(repo,kind,session,pr) DO UPDATE SET task=excluded.task
                RETURNING *""", (repo, kind, session.strip(), pr, task.strip(), now())).fetchone()
            return dict(row)

    def watches(self):
        with closing(self.connect()) as db:
            return [dict(r) for r in db.execute("SELECT * FROM watches ORDER BY id")]

    def toggle(self, watch, active):
        with closing(self.connect()) as db, db:
            row = db.execute("""UPDATE watches SET active=?, checked=CASE WHEN active=0 AND ? THEN ? ELSE checked END
                WHERE id=? RETURNING *""", (active, active, now(), watch)).fetchone()
            if row is None:
                raise ValueError("Unknown watch")
            return dict(row)

    def record(self, watch, key, payload):
        with closing(self.connect()) as db, db:
            db.execute("""INSERT OR IGNORE INTO deliveries(watch,event_key,payload,created)
                SELECT id,?,?,? FROM watches WHERE id=? AND active=1""",
                       (key, json.dumps(payload), now(), watch))

    def checkpoint(self, watch, checked, error=None):
        with closing(self.connect()) as db, db:
            db.execute("UPDATE watches SET checked=coalesce(?,checked),error=? WHERE id=?",
                       (checked, error, watch))

    def inbox(self, session="", after=0, pending=True, limit=100, latest=False):
        order = "DESC" if latest else "ASC"
        with closing(self.connect()) as db:
            rows = db.execute(f"""SELECT d.id,w.repo,w.kind,w.session,w.task,d.payload,d.created,d.acknowledged
                FROM deliveries d JOIN watches w ON d.watch=w.id WHERE d.id>?
                AND (?='' OR w.session=?) AND (?=0 OR acknowledged IS NULL)
                ORDER BY d.id {order} LIMIT ?""", (after, session, session, pending, limit))
            return [dict(dict(r), payload=json.loads(r["payload"])) for r in rows]

    def acknowledge(self, session, delivery):
        with closing(self.connect()) as db, db:
            row = db.execute("""UPDATE deliveries SET acknowledged=coalesce(acknowledged,?)
                WHERE id=? AND watch IN (SELECT id FROM watches WHERE session=?) RETURNING id""",
                             (now(), delivery, session)).fetchone()
            if not row:
                raise ValueError("Unknown delivery for this session")
            return {"acknowledged": delivery}

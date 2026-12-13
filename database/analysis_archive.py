import hashlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock

from pydantic import BaseModel


ARCHIVE_SCHEMA = """
CREATE TABLE IF NOT EXISTS research_history (
    kind TEXT NOT NULL,
    entity TEXT NOT NULL,
    knowledge_at TEXT NOT NULL,
    saved_at TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    payload TEXT NOT NULL,
    PRIMARY KEY (kind, entity, fingerprint)
);
CREATE INDEX IF NOT EXISTS research_history_cutoff
ON research_history (kind, entity, knowledge_at, saved_at);
"""


def timestamp(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Archive timestamps require a timezone")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def append_record(con: sqlite3.Connection, kind: str, entity: str, payload: str,
                  knowledge_at: datetime, saved_at: datetime):
    fingerprint = hashlib.sha256(payload.encode()).hexdigest()
    con.execute(
        """INSERT INTO research_history (kind, entity, knowledge_at, saved_at, fingerprint, payload)
           VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(kind, entity, fingerprint) DO NOTHING""",
        (kind, entity, timestamp(knowledge_at), timestamp(saved_at), fingerprint, payload),
    )


class ResearchArchive:
    """Private evidence and reports. Each browser session owns its own in-memory archive."""

    def __init__(self, path: str | Path = ":memory:"):
        self.con = sqlite3.connect(path, check_same_thread=False)
        self.lock = RLock()
        self.con.executescript(ARCHIVE_SCHEMA)

    def add(self, kind: str, entity: str, evidence: BaseModel, knowledge_at: datetime, saved_at: datetime):
        with self.lock, self.con:
            append_record(self.con, kind, entity, evidence.model_dump_json(), knowledge_at, saved_at)

    def entries(self, kind: str, entity: str, as_of: datetime, model: type[BaseModel]) -> list:
        with self.lock:
            rows = self.con.execute(
                """SELECT payload FROM research_history WHERE kind = ? AND entity = ?
                   AND knowledge_at <= ? AND saved_at <= ? ORDER BY knowledge_at, saved_at, rowid""",
                (kind, entity, timestamp(as_of), timestamp(as_of)),
            ).fetchall()
        return [model.model_validate_json(payload) for (payload,) in rows]

    def close(self):
        with self.lock:
            self.con.close()

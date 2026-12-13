import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


SCHEMA = """
CREATE TABLE IF NOT EXISTS public_feed (
    key TEXT PRIMARY KEY,
    payload TEXT,
    fetched_at TEXT,
    attempted_at TEXT NOT NULL,
    error TEXT,
    retry_at TEXT
);
"""


@dataclass(frozen=True)
class CacheEntry:
    payload: str | None
    fetched_at: datetime | None
    attempted_at: datetime
    error: str | None
    retry_at: datetime | None


class PublicCache:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as con, con:
            con.execute(SCHEMA)

    def connect(self):
        return sqlite3.connect(self.path, timeout=5)

    def get(self, key: str) -> CacheEntry | None:
        with closing(self.connect()) as con:
            row = con.execute(
                "SELECT payload, fetched_at, attempted_at, error, retry_at FROM public_feed WHERE key = ?",
                (key,),
            ).fetchone()
        if row is None:
            return None
        payload, fetched, attempted, error, retry = row
        return CacheEntry(
            payload, datetime.fromisoformat(fetched) if fetched else None,
            datetime.fromisoformat(attempted), error, datetime.fromisoformat(retry) if retry else None,
        )

    def save(self, key: str, payload: str, now: datetime):
        with closing(self.connect()) as con, con:
            con.execute(
                """INSERT INTO public_feed (key, payload, fetched_at, attempted_at) VALUES (?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET payload=excluded.payload, fetched_at=excluded.fetched_at,
                    attempted_at=excluded.attempted_at, error=NULL, retry_at=NULL""",
                (key, payload, now.isoformat(), now.isoformat()),
            )

    def fail(self, key: str, now: datetime, error: str, retry_at: datetime | None):
        with closing(self.connect()) as con, con:
            con.execute(
                """INSERT INTO public_feed (key, attempted_at, error, retry_at) VALUES (?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET attempted_at=excluded.attempted_at,
                    error=excluded.error, retry_at=excluded.retry_at""",
                (key, now.isoformat(), error, retry_at.isoformat() if retry_at else None),
            )

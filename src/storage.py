"""SQLite storage. Single file at data/threads.db. No server needed."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "threads.db"


SCHEMA = """
CREATE TABLE IF NOT EXISTS threads (
    id              TEXT PRIMARY KEY,        -- platform:native_id
    platform        TEXT NOT NULL,
    native_id       TEXT NOT NULL,
    product_id      TEXT NOT NULL,           -- which product this matched
    url             TEXT NOT NULL,
    title           TEXT NOT NULL,
    body            TEXT NOT NULL,
    author          TEXT,
    score           INTEGER,                 -- platform-native upvotes
    comment_count   INTEGER,
    created_at      INTEGER NOT NULL,        -- unix ts of original post
    discovered_at   INTEGER NOT NULL,        -- unix ts when scraper found it
    relevance       INTEGER,                 -- 0-10 from AI filter
    relevance_note  TEXT,                    -- AI's one-line reasoning
    draft           TEXT,                    -- AI-drafted founder reply
    draft_model     TEXT,
    status          TEXT NOT NULL DEFAULT 'new',
    -- new | filtered_in | filtered_out | drafted | posted | dismissed
    posted_at       INTEGER
);

CREATE INDEX IF NOT EXISTS idx_threads_status ON threads(status);
CREATE INDEX IF NOT EXISTS idx_threads_product ON threads(product_id);
CREATE INDEX IF NOT EXISTS idx_threads_discovered ON threads(discovered_at);
"""


@dataclass
class Thread:
    id: str
    platform: str
    native_id: str
    product_id: str
    url: str
    title: str
    body: str
    author: str | None = None
    score: int | None = None
    comment_count: int | None = None
    created_at: int = 0
    discovered_at: int = field(default_factory=lambda: int(datetime.now(timezone.utc).timestamp()))
    relevance: int | None = None
    relevance_note: str | None = None
    draft: str | None = None
    draft_model: str | None = None
    status: str = "new"
    posted_at: int | None = None

    @classmethod
    def make_id(cls, platform: str, native_id: str) -> str:
        return f"{platform}:{native_id}"

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Thread:
        return cls(**dict(row))


@contextmanager
def db() -> Iterator[sqlite3.Connection]:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def upsert_thread(t: Thread) -> bool:
    """Insert if new, no-op if seen before. Returns True if newly inserted."""
    with db() as conn:
        existing = conn.execute("SELECT 1 FROM threads WHERE id = ?", (t.id,)).fetchone()
        if existing:
            return False
        conn.execute(
            """
            INSERT INTO threads (
                id, platform, native_id, product_id, url, title, body, author,
                score, comment_count, created_at, discovered_at, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                t.id,
                t.platform,
                t.native_id,
                t.product_id,
                t.url,
                t.title,
                t.body,
                t.author,
                t.score,
                t.comment_count,
                t.created_at,
                t.discovered_at,
                t.status,
            ),
        )
        return True


def update_filter(thread_id: str, score: int | None, note: str, status: str) -> None:
    with db() as conn:
        conn.execute(
            "UPDATE threads SET relevance = ?, relevance_note = ?, status = ? WHERE id = ?",
            (score, note, status, thread_id),
        )


def update_draft(thread_id: str, draft: str, model: str) -> None:
    with db() as conn:
        conn.execute(
            "UPDATE threads SET draft = ?, draft_model = ?, status = 'drafted' WHERE id = ?",
            (draft, model, thread_id),
        )


def mark_posted(thread_id: str) -> None:
    with db() as conn:
        conn.execute(
            "UPDATE threads SET status = 'posted', posted_at = ? WHERE id = ?",
            (int(datetime.now(timezone.utc).timestamp()), thread_id),
        )


def mark_dismissed(thread_id: str) -> None:
    with db() as conn:
        conn.execute(
            "UPDATE threads SET status = 'dismissed' WHERE id = ?",
            (thread_id,),
        )


def get_threads(
    status: str | None = None,
    product_id: str | None = None,
    platform: str | None = None,
    limit: int = 100,
) -> list[Thread]:
    sql = "SELECT * FROM threads WHERE 1=1"
    params: list = []
    if status:
        sql += " AND status = ?"
        params.append(status)
    if product_id:
        sql += " AND product_id = ?"
        params.append(product_id)
    if platform:
        sql += " AND platform = ?"
        params.append(platform)
    sql += " ORDER BY relevance DESC NULLS LAST, discovered_at DESC LIMIT ?"
    params.append(limit)
    with db() as conn:
        rows = conn.execute(sql, params).fetchall()
        return [Thread.from_row(r) for r in rows]


def get_thread(thread_id: str) -> Thread | None:
    with db() as conn:
        row = conn.execute("SELECT * FROM threads WHERE id = ?", (thread_id,)).fetchone()
        return Thread.from_row(row) if row else None


def stats() -> dict:
    with db() as conn:
        rows = conn.execute(
            "SELECT status, COUNT(*) AS n FROM threads GROUP BY status"
        ).fetchall()
        return {r["status"]: r["n"] for r in rows}


def kpi_new_today() -> int:
    cutoff = int(datetime.now(timezone.utc).timestamp()) - 86400
    with db() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM threads WHERE discovered_at >= ? AND status IN ('new', 'filtered_in')",
            (cutoff,),
        ).fetchone()
        return row["n"] if row else 0


def kpi_drafted_ready() -> int:
    with db() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM threads WHERE status = 'drafted' AND posted_at IS NULL"
        ).fetchone()
        return row["n"] if row else 0


def kpi_posted_this_week() -> int:
    cutoff = int(datetime.now(timezone.utc).timestamp()) - 7 * 86400
    with db() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM threads WHERE status = 'posted' AND posted_at >= ?",
            (cutoff,),
        ).fetchone()
        return row["n"] if row else 0


def kpi_streak_days() -> int:
    with db() as conn:
        rows = conn.execute(
            "SELECT DISTINCT date(posted_at, 'unixepoch') AS d FROM threads WHERE posted_at IS NOT NULL ORDER BY d DESC"
        ).fetchall()
    if not rows:
        return 0
    dates = [r["d"] for r in rows]
    today = datetime.now(timezone.utc).date().isoformat()
    if dates[0] != today:
        yesterday = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
        if dates[0] != yesterday:
            return 0
    streak = 0
    expected = datetime.strptime(dates[0], "%Y-%m-%d").date()
    for d_str in dates:
        d = datetime.strptime(d_str, "%Y-%m-%d").date()
        if d == expected:
            streak += 1
            expected -= timedelta(days=1)
        elif d < expected:
            break
    return streak


def kpi_next_to_post() -> Thread | None:
    with db() as conn:
        row = conn.execute(
            "SELECT * FROM threads WHERE status IN ('new', 'filtered_in', 'drafted') AND posted_at IS NULL ORDER BY relevance DESC NULLS LAST, discovered_at DESC LIMIT 1"
        ).fetchone()
        return Thread.from_row(row) if row else None


def delete_test_threads() -> int:
    """Delete threads where id or native_id looks like test data."""
    with db() as conn:
        cur = conn.execute(
            "DELETE FROM threads WHERE id LIKE '%:test%' OR native_id LIKE 'test%'"
        )
        return cur.rowcount

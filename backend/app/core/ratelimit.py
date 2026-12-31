"""Shared (database-backed) rate-limit backend for multi-instance deployments.

`AEGISTRACE_RATE_LIMIT_BACKEND=db` switches `get_auth` from the in-process token
bucket to a fixed-window counter in the `rate_limit_counters` table. Windows are
one minute long; the counter row is claimed with an atomic UPSERT
(`INSERT ... ON CONFLICT DO UPDATE ... RETURNING count`), which is safe across
processes on SQLite (single writer) and PostgreSQL (row-level locking).

Semantics differ slightly from the token bucket: a fixed window allows up to
`per_minute` requests per minute per key with no burst carry-over. That is the
standard tradeoff for a shared counter; document it rather than hide it.
"""

from __future__ import annotations

import time

from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

_WINDOW_SECONDS = 60


def db_rate_limit_allow(factory: sessionmaker, subject: str, per_minute: int,
                        now: float | None = None) -> bool:
    """Increment the counter for `subject` in the current window; return allowed?"""
    ts = time.time() if now is None else now
    window = int(ts // _WINDOW_SECONDS)
    bucket = f"{subject}:{window}"
    with factory() as db:
        count = db.execute(
            text(
                "INSERT INTO rate_limit_counters (bucket, window_start, count) "
                "VALUES (:bucket, :window, 1) "
                "ON CONFLICT(bucket) DO UPDATE SET count = rate_limit_counters.count + 1 "
                "RETURNING count"
            ),
            {"bucket": bucket, "window": window},
        ).scalar_one()
        # opportunistic cleanup of expired windows keeps the table bounded
        db.execute(
            text("DELETE FROM rate_limit_counters WHERE window_start < :cutoff"),
            {"cutoff": window - 2},
        )
        db.commit()
        return int(count) <= max(1, per_minute)


def reset_db_rate_limits(factory: sessionmaker) -> None:
    """Test/maintenance helper: clear all shared counters."""
    with factory() as db:
        db.execute(text("DELETE FROM rate_limit_counters"))
        db.commit()

"""Database engine and session management (SQLAlchemy 2.0, sync).

SQLite is used for local development and tests; PostgreSQL is the production
target via DATABASE_URL. JSON columns and recursive CTEs are supported on both.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.config import get_settings


def normalize_database_url(url: str) -> str:
    """Route plain PostgreSQL URLs through the psycopg (v3) driver.

    Accepts `postgres://…`, `postgresql://…` and `postgresql+psycopg://…`, so operators
    do not have to remember the SQLAlchemy driver suffix (the `postgres` extra installs
    `psycopg[binary]`). SQLite URLs are returned unchanged.
    """
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


def make_engine(database_url: str | None = None) -> Engine:
    url = normalize_database_url(database_url or get_settings().database_url)
    kwargs: dict = {"future": True}
    if url.startswith("sqlite"):
        # 30s busy timeout: concurrent writers queue instead of failing with "database is locked"
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
    elif url.startswith("postgresql"):
        # recycle dead connections quietly (matters behind proxies / PG restarts)
        kwargs["pool_pre_ping"] = True
    engine = create_engine(url, **kwargs)

    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _fk_on(dbapi_conn, _record):  # pragma: no cover - driver hook
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            # WAL lets readers proceed during writes; busy_timeout makes writers wait instead of failing.
            cursor.execute("PRAGMA busy_timeout=30000")
            try:
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.execute("PRAGMA synchronous=NORMAL")
            except Exception:  # pragma: no cover - e.g. read-only or in-memory files
                pass
            cursor.close()

    return engine


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """Transactional scope: commit on success, rollback on error."""
    s = factory()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()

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
    settings = get_settings()
    kwargs: dict = {"future": True}
    if url.startswith("sqlite"):
        # 30s busy timeout: concurrent writers queue instead of failing with "database is locked"
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
    elif url.startswith("postgresql"):
        # recycle dead connections quietly (matters behind proxies / PG restarts)
        kwargs["pool_pre_ping"] = True
        kwargs["pool_size"] = max(1, int(settings.db_pool_size))
        kwargs["max_overflow"] = max(0, int(settings.db_max_overflow))
        kwargs["pool_timeout"] = max(1, int(settings.db_pool_timeout))
        kwargs["pool_recycle"] = max(60, int(settings.db_pool_recycle))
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

    elif url.startswith("postgresql") and int(settings.db_statement_timeout_ms) > 0:

        @event.listens_for(engine, "connect")
        def _pg_timeout(dbapi_conn, _record):  # pragma: no cover - driver hook
            try:
                cursor = dbapi_conn.cursor()
                cursor.execute(f"SET statement_timeout TO {int(settings.db_statement_timeout_ms)}")
                cursor.close()
            except Exception:
                pass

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

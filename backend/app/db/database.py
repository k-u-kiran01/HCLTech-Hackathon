"""
Synchronous SQLAlchemy 2.0 database engine, session factory, and initialization.

Why synchronous SQLAlchemy + stdlib sqlite3?
- CodeSense runs blocking ingestion/retrieval work in background threads and
  FastAPI's threadpool (plain `def` endpoints).
- Using synchronous SQLAlchemy avoids async-driver pitfalls (`aiosqlite`) and
  allows background worker threads to open short-lived sessions safely.
"""

from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings


# Create the synchronous SQLite engine.
# `check_same_thread=False` is required so FastAPI's worker threadpool and
# background ingestion threads can each safely use sessions from this engine.
engine = create_engine(
    settings.resolved_database_url,
    connect_args={"check_same_thread": False},
)


@event.listens_for(engine, "connect")
def _configure_sqlite_connection(dbapi_connection, _connection_record) -> None:
    """
    Configure every new SQLite connection for reliability and concurrency:
    - PRAGMA foreign_keys=ON: enforces ForeignKey constraints and ON DELETE CASCADE.
    - PRAGMA journal_mode=WAL: allows readers (e.g., GET /status polling) to run
      concurrently with background ingestion writes without locking errors.
    - PRAGMA busy_timeout=5000: waits up to 5 seconds if another thread is writing.
    """
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
    finally:
        cursor.close()


# Session factory used by FastAPI dependencies and background worker callbacks.
# `expire_on_commit=False` keeps ORM attributes readable after commit without
# triggering extra queries on closed/detached instances.
SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    """Base class for all CodeSense SQLAlchemy ORM models."""


def init_db() -> None:
    """
    Register all ORM models and create any missing tables in the SQLite database.

    Called once at FastAPI startup (and by `scripts/smoke_check.py`).
    Importing `app.db.models` ensures every table is attached to `Base.metadata`.
    """
    import app.db.models  # noqa: F401 — side-effect import registers ORM tables

    Base.metadata.create_all(bind=engine)


def get_db() -> Generator[Session, None, None]:
    """
    FastAPI dependency that provides one database session per HTTP request
    and guarantees the session is closed once the request finishes.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

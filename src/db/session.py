"""
Engine/session setup.

DATABASE_URL defaults to a local SQLite file so the project runs with zero
external infra for the take-home. Swapping to Postgres for production is a
one-line env var change — the tool layer uses only portable SQLAlchemy
Core/ORM constructs (no SQLite-specific syntax), including the atomic
UPDATE ... WHERE pattern used for the oversell guard, which works
identically under Postgres row-level locking semantics.
"""
import os
from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from src.db.models import Base

DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///./kirana_store.db")

_connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=_connect_args, future=True)

if DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, _):
        # WAL mode lets readers proceed while a writer holds the lock,
        # and busy_timeout avoids spurious "database is locked" errors
        # when two tool calls race (see concurrency hard-part).
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA busy_timeout=5000;")
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.close()

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


def init_db() -> None:
    """Create all tables if they don't exist. Safe to call on every boot —
    this is how 'survives a restart' is satisfied without a manual step."""
    Base.metadata.create_all(bind=engine)


@contextmanager
def get_session():
    """Yield a session wrapped in a transaction. Callers that need
    multiple statements to commit-or-rollback together (e.g. finalize_bill)
    should do all their work inside one `with get_session() as s:` block."""
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

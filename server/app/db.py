"""SQLAlchemy database engine and request-scoped session configuration."""

from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.models import Base as Base


def _configure_sqlite_connection(dbapi_connection, _connection_record) -> None:
    """Apply required SQLite safety and concurrency pragmas per connection."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.close()


def _begin_immediate(connection) -> None:
    """Take the write lock when a transaction starts, not at its first write.

    A deferred transaction reads the member or card status first and writes later. Another
    connection can commit a status change in between, and the debit then runs anyway (audit
    finding 4). BEGIN IMMEDIATE keeps the read and the write in one locked transaction.
    """
    connection.exec_driver_sql("BEGIN IMMEDIATE")


def make_engine(database_url: str) -> Engine:
    """Build an engine with the production configuration. Tests use this same function."""
    if not database_url.startswith("sqlite"):
        return create_engine(database_url, pool_pre_ping=True)
    engine = create_engine(
        database_url,
        connect_args={"check_same_thread": False, "timeout": 5},
        pool_pre_ping=True,
    )
    event.listen(engine, "connect", _configure_sqlite_connection)
    event.listen(engine, "begin", _begin_immediate)
    return engine


settings = get_settings()
engine = make_engine(settings.database_url)


SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
)


def get_session() -> Generator[Session, None, None]:
    """Yield a request-scoped session without taking ownership of its commit."""
    session = SessionLocal()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

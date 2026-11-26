"""Database fixtures for integration tests.

These need a real Postgres. `tests/conftest.py` has already pointed the process
at a `*_test` database (never the personal one); if that database doesn't exist
yet but the server is up, it's created here. When no Postgres server is
reachable at all, every test in `tests/integration/` skips itself - CI provides
the service.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from urllib.parse import urlsplit, urlunsplit

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.orm import Session

from app.core.config import get_settings

SessionFactory = Callable[[], AbstractContextManager[Session]]


def _can_connect(url: str) -> bool:
    try:
        engine = create_engine(url)
        engine.connect().close()
        engine.dispose()
        return True
    except Exception:
        return False


def _create_test_database(url: str) -> bool:
    """CREATE DATABASE via the server's maintenance db. False if the server is down."""
    parts = urlsplit(url)
    name = parts.path.lstrip("/")
    assert name.endswith("_test"), name  # tests/conftest.py guarantees this
    admin = create_engine(
        urlunsplit(parts._replace(path="/postgres")), isolation_level="AUTOCOMMIT"
    )
    try:
        with admin.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
        return True
    except Exception:
        return False
    finally:
        admin.dispose()


@pytest.fixture(scope="session")
def db_url() -> str:
    url = get_settings().database_url
    if not url.startswith("postgresql"):
        pytest.skip("DATABASE_URL is not PostgreSQL")
    if not _can_connect(url) and not (_create_test_database(url) and _can_connect(url)):
        pytest.skip("no reachable Postgres (start it with `make up`)")
    return url


@pytest.fixture(scope="session")
def migrated_engine(db_url: str) -> Iterator[Engine]:
    engine = create_engine(db_url, future=True)
    cfg = Config("alembic.ini")
    command.upgrade(cfg, "head")  # idempotent if already at head
    yield engine
    engine.dispose()


@pytest.fixture
def db_session(migrated_engine: Engine) -> Iterator[Session]:
    """A session wrapped in a transaction that is rolled back after each test,
    so tests never see each other's rows."""
    connection = migrated_engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, expire_on_commit=False)
    try:
        yield session
    finally:
        session.close()
        transaction.rollback()
        connection.close()


@pytest.fixture
def raw_connection(migrated_engine: Engine) -> Iterator[Connection]:
    """A plain connection for schema introspection queries (pg_catalog etc.)."""
    with migrated_engine.connect() as conn:
        yield conn


@pytest.fixture
def session_factory(db_session: Session) -> SessionFactory:
    """A `session_factory` that hands services the test's rolled-back session and
    neither commits nor closes it - lets `IngestionService(...)` / `JobService(...)`
    / etc. run against the same transaction the test seeds into."""

    @contextmanager
    def _factory() -> Iterator[Session]:
        yield db_session

    return _factory

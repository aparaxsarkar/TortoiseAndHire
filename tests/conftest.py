"""Shared test fixtures."""

from __future__ import annotations

import os
from collections.abc import Iterator
from urllib.parse import urlsplit, urlunsplit

import pytest
import structlog

from app.core.config import Settings, get_settings
from app.core.observability import metrics

TEST_DB_SUFFIX = "_test"


def to_test_database_url(url: str) -> str:
    """`.../tortoiseandhire` -> `.../tortoiseandhire_test`; already `_test` -> unchanged."""
    parts = urlsplit(url)
    name = parts.path.lstrip("/")
    if name.endswith(TEST_DB_SUFFIX):
        return url
    return urlunsplit(parts._replace(path=f"/{name}{TEST_DB_SUFFIX}"))


# The personal database holds real application history, and `.env` points at it.
# Before anything reads settings, repoint the whole test process at a database
# whose name ends in `_test`: TEST_DATABASE_URL if given, else DATABASE_URL with
# `_test` appended (CI's is already `tortoiseandhire_test`). A plain `pytest` can
# therefore never touch real data.
_url = os.environ.get("TEST_DATABASE_URL") or to_test_database_url(Settings().database_url)
if not urlsplit(_url).path.endswith(TEST_DB_SUFFIX):
    raise RuntimeError(f"TEST_DATABASE_URL must name a database ending in {TEST_DB_SUFFIX!r}")
os.environ["DATABASE_URL"] = _url


@pytest.fixture(autouse=True)
def _isolate_global_state() -> Iterator[None]:
    """structlog config, the cached Settings, and the metrics registry are all
    process-global; reset them around every test so order can't matter."""
    get_settings.cache_clear()
    metrics.reset()
    yield
    structlog.reset_defaults()
    get_settings.cache_clear()
    metrics.reset()

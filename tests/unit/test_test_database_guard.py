"""The test suite never runs against the personal database (tests/conftest.py)."""

from __future__ import annotations

from urllib.parse import urlsplit

import pytest

from app.core.config import get_settings
from tests.conftest import to_test_database_url


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "postgresql+psycopg://u:p@localhost:5432/tortoiseandhire",
            "postgresql+psycopg://u:p@localhost:5432/tortoiseandhire_test",
        ),
        (
            "postgresql+psycopg://u:p@localhost:5432/tortoiseandhire_test",
            "postgresql+psycopg://u:p@localhost:5432/tortoiseandhire_test",
        ),
        (
            "postgresql+psycopg://u:p@db.example:5432/app?sslmode=require",
            "postgresql+psycopg://u:p@db.example:5432/app_test?sslmode=require",
        ),
    ],
)
def test_to_test_database_url(url: str, expected: str) -> None:
    assert to_test_database_url(url) == expected


def test_the_running_suite_points_at_a_test_database() -> None:
    assert urlsplit(get_settings().database_url).path.endswith("_test")

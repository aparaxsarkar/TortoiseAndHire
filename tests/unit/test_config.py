from __future__ import annotations

import pytest

from app.core.config import Settings, get_settings


def test_defaults() -> None:
    s = Settings(_env_file=None)
    assert s.env == "development"
    assert s.is_production is False
    assert s.deployment == "personal"
    assert s.metrics_enabled is True
    assert s.database_url.startswith("postgresql+psycopg://")


def test_reads_prefixed_env_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TORTOISEANDHIRE_ENV", "production")
    monkeypatch.setenv("TORTOISEANDHIRE_API_TOKEN", "secret-xyz")
    monkeypatch.setenv("TORTOISEANDHIRE_LOG_LEVEL", "DEBUG")
    s = Settings(_env_file=None)
    assert s.env == "production"
    assert s.is_production is True
    assert s.api_token == "secret-xyz"
    assert s.log_level == "DEBUG"


def test_database_url_has_no_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@host:5432/db")
    monkeypatch.delenv("TORTOISEANDHIRE_DATABASE_URL", raising=False)
    s = Settings(_env_file=None)
    assert s.database_url.endswith("@host:5432/db")


def test_invalid_env_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TORTOISEANDHIRE_ENV", "staging")
    with pytest.raises(ValueError):
        Settings(_env_file=None)


def test_invalid_deployment_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TORTOISEANDHIRE_DEPLOYMENT", "staging")
    with pytest.raises(ValueError):
        Settings(_env_file=None)


@pytest.mark.parametrize("netloc_host", ["localhost", "127.0.0.1", "[::1]"])
def test_demo_deployment_rejects_a_local_database_url(
    monkeypatch: pytest.MonkeyPatch, netloc_host: str
) -> None:
    """ADR-0006 addendum: the public demo must never silently run against a
    local database - this is exactly the shape of the incident that took
    `ingest` down for two days (a missing DATABASE_URL falling back to the
    local-dev default)."""
    monkeypatch.setenv("TORTOISEANDHIRE_DEPLOYMENT", "demo")
    monkeypatch.setenv("DATABASE_URL", f"postgresql+psycopg://u:p@{netloc_host}:5432/db")
    with pytest.raises(ValueError, match="local database"):
        Settings(_env_file=None)


def test_demo_deployment_accepts_a_real_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TORTOISEANDHIRE_DEPLOYMENT", "demo")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@ep-demo.aws.neon.tech/db")
    s = Settings(_env_file=None)
    assert s.deployment == "demo"


def test_personal_deployment_allows_a_local_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TORTOISEANDHIRE_DEPLOYMENT", "personal")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@localhost:5432/db")
    s = Settings(_env_file=None)
    assert s.deployment == "personal"


def test_get_settings_is_cached() -> None:
    assert get_settings() is get_settings()


def test_private_dir_defaults_outside_the_repo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TORTOISEANDHIRE_PRIVATE_DIR", raising=False)
    assert Settings(_env_file=None).private_dir == "~/.local/share/TortoiseAndHire-private"
    monkeypatch.setenv("TORTOISEANDHIRE_PRIVATE_DIR", "/tmp/elsewhere")
    assert Settings(_env_file=None).private_dir == "/tmp/elsewhere"


def test_the_ai_key_is_the_pipelines_own_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    # The SDK's ANTHROPIC_API_KEY may belong to another account on this machine.
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-the-other-account")
    monkeypatch.delenv("TORTOISEANDHIRE_ANTHROPIC_API_KEY", raising=False)
    assert Settings(_env_file=None).anthropic_api_key is None  # type: ignore[call-arg]
    monkeypatch.setenv("TORTOISEANDHIRE_ANTHROPIC_API_KEY", "sk-ant-pipeline")
    key = Settings(_env_file=None).anthropic_api_key  # type: ignore[call-arg]
    assert key is not None and key.get_secret_value() == "sk-ant-pipeline"
    assert "sk-ant-pipeline" not in repr(Settings(_env_file=None))  # type: ignore[call-arg]

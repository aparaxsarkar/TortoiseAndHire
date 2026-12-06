"""The database ledger behind LLMClient: spend, cache, batches - against a real Postgres."""

from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.llm import (
    BatchItem,
    CallRecord,
    LLMRequest,
    MissingAPIKeyError,
    Outcome,
    PendingCall,
    Purpose,
    SpendCapReached,
    Usage,
)
from app.llm.fake import FakeProvider
from app.llm.routes import HAIKU, SONNET
from app.models import Company, Job, LlmCall
from app.services.llm import RepositoryLedger, build_llm_client, caps_from, spend
from tests.integration.conftest import SessionFactory

LONG_AGO = dt.datetime(2000, 1, 1, tzinfo=dt.UTC)


def _record(
    key: str = "k1",
    *,
    cost: str = "0.01",
    outcome: Outcome = Outcome.OK,
    job: uuid.UUID | None = None,
) -> CallRecord:
    return CallRecord(
        purpose="draft",
        provider="fake",
        model=SONNET,
        cache_key=key,
        prompt_version="1",
        outcome=outcome,
        usage=Usage(input_tokens=10, cache_read_tokens=20, output_tokens=30),
        cost_usd=Decimal(cost),
        batch=False,
        served_model=SONNET,
        stop_reason="end_turn",
        job_id=job,
        response_text="the answer" if outcome is Outcome.OK else None,
    )


def _job(session: Session) -> uuid.UUID:
    company = Company(name="Acme", normalized_name=f"acme-{uuid.uuid4()}")
    session.add(company)
    session.flush()
    job = Job(
        company_id=company.id, title="Software Engineer", normalized_title="software engineer"
    )
    session.add(job)
    session.flush()
    return job.id


@pytest.fixture
def ledger(session_factory: SessionFactory) -> RepositoryLedger:
    return RepositoryLedger(session_factory)


def test_a_call_is_recorded_and_its_answer_cached(
    ledger: RepositoryLedger, db_session: Session
) -> None:
    key = f"key-{uuid.uuid4()}"
    before = ledger.spent_since(LONG_AGO)
    job = _job(db_session)
    ledger.record(_record(key, cost="0.012345", job=job))
    assert ledger.spent_since(LONG_AGO) - before == Decimal("0.012345")
    hit = ledger.cached(key)
    assert hit is not None and (hit.text, hit.model, hit.stop_reason) == (
        "the answer",
        SONNET,
        "end_turn",
    )
    row = db_session.scalars(select(LlmCall).where(LlmCall.cache_key == key)).one()
    assert (row.status, row.input_tokens, row.cache_read_tokens, row.output_tokens, row.job_id) == (
        "ok", 10, 20, 30, job,
    )  # fmt: skip


def test_failures_and_refusals_are_never_served_from_the_cache(ledger: RepositoryLedger) -> None:
    key = f"key-{uuid.uuid4()}"
    ledger.record(_record(key, outcome=Outcome.ERROR, cost="0"))
    ledger.record(_record(key, outcome=Outcome.REFUSED, cost="0.001"))
    assert ledger.cached(key) is None
    assert ledger.cached("never-seen") is None


def test_spend_counts_only_the_window(ledger: RepositoryLedger) -> None:
    ledger.record(_record(f"key-{uuid.uuid4()}", cost="0.5"))
    future = dt.datetime.now(dt.UTC) + dt.timedelta(minutes=5)
    assert ledger.spent_since(future) == 0


def test_a_batch_holds_its_reservation_until_settled(ledger: RepositoryLedger) -> None:
    batch_id = f"msgbatch_{uuid.uuid4().hex}"
    before = ledger.spent_since(LONG_AGO)
    pending = [
        PendingCall(
            f"judge-{i}", "judge", "fake", HAIKU, f"bk-{batch_id}-{i}", "1", Decimal("0.25")
        )
        for i in range(2)
    ]
    ledger.reserve_batch(batch_id, pending)
    assert ledger.spent_since(LONG_AGO) - before == Decimal("0.50")
    assert batch_id in ledger.pending_batches()
    assert [p.custom_id for p in ledger.pending_items(batch_id)] == ["judge-0", "judge-1"]

    settled = _record(f"bk-{batch_id}-0", cost="0.001")
    ledger.resolve(batch_id, "judge-0", settled)
    assert ledger.spent_since(LONG_AGO) - before == Decimal("0.251")  # real cost + one reservation
    assert [p.custom_id for p in ledger.pending_items(batch_id)] == ["judge-1"]
    assert ledger.cached(f"bk-{batch_id}-0") is not None

    with pytest.raises(KeyError):
        ledger.resolve(batch_id, "judge-0", settled)  # already settled
    ledger.resolve(batch_id, "judge-1", _record(f"bk-{batch_id}-1", cost="0.002"))
    assert batch_id not in ledger.pending_batches()


def test_deleting_a_job_keeps_what_was_spent(ledger: RepositoryLedger, db_session: Session) -> None:
    job = _job(db_session)
    key = f"key-{uuid.uuid4()}"
    ledger.record(_record(key, job=job))
    db_session.delete(db_session.get(Job, job))
    db_session.flush()
    row = db_session.scalars(select(LlmCall).where(LlmCall.cache_key == key)).one()
    db_session.refresh(row)
    assert row.job_id is None and row.cost_usd == Decimal("0.01")


def test_the_client_end_to_end_stops_at_the_cap(session_factory: SessionFactory) -> None:
    settings = Settings(_env_file=None, llm_daily_cap_usd=1000, llm_monthly_cap_usd=1000)
    client = build_llm_client(settings, provider=FakeProvider(), session_factory=session_factory)
    marker = uuid.uuid4().hex
    request = LLMRequest(Purpose.DRAFT, SONNET, "Instructions.", f"posting {marker}", 500)
    first = client.complete(request)
    assert first.ok and not first.cached and first.cost_usd > 0
    assert client.complete(request).cached

    spent_today, _ = client.spent()
    tight = Settings(
        _env_file=None, llm_daily_cap_usd=float(spent_today) + 0.0001, llm_monthly_cap_usd=1000
    )
    capped = build_llm_client(tight, provider=FakeProvider(), session_factory=session_factory)
    with pytest.raises(SpendCapReached, match="daily"):
        capped.complete(LLMRequest(Purpose.DRAFT, SONNET, "Instructions.", f"other {marker}", 500))

    batch = client.submit_batch(
        [BatchItem(f"j-{marker[:8]}", LLMRequest(Purpose.JUDGE, HAIKU, "I.", marker, 200))]
    )
    assert batch.batch_id is not None and batch.sent == 1


def test_caps_come_from_settings() -> None:
    caps = caps_from(
        Settings(
            _env_file=None, llm_daily_cap_usd=5, llm_monthly_cap_usd=50, timezone="America/New_York"
        )
    )
    assert (caps.daily_usd, caps.monthly_usd, caps.timezone) == (
        Decimal(5),
        Decimal(50),
        "America/New_York",
    )


def test_the_default_client_is_anthropic_with_the_pipelines_own_key() -> None:
    from app.llm.anthropic_provider import AnthropicProvider

    client = build_llm_client(Settings(anthropic_api_key="sk-ant-api03-test-key-wxyz"))
    assert isinstance(client.provider, AnthropicProvider)
    assert client.provider.key_hint == "…wxyz"


@pytest.mark.parametrize("key", [None, "", "   "])
def test_no_key_is_an_error_never_a_fallback(
    key: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Another account's credentials on this machine must not be used instead.
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-the-other-account")
    with pytest.raises(MissingAPIKeyError, match="TORTOISEANDHIRE_ANTHROPIC_API_KEY"):
        build_llm_client(Settings(anthropic_api_key=key))


def test_spend_reads_the_ledger_without_a_key(
    ledger: RepositoryLedger, session_factory: SessionFactory
) -> None:
    now = dt.datetime.now(dt.UTC)
    today_before, month_before = spend(
        Settings(anthropic_api_key=None), session_factory=session_factory, now=now
    )
    ledger.record(_record(f"key-{uuid.uuid4()}", cost="0.25"))
    later = now + dt.timedelta(seconds=5)
    today, month = spend(
        Settings(anthropic_api_key=None), session_factory=session_factory, now=later
    )
    assert (today - today_before, month - month_before) == (Decimal("0.25"), Decimal("0.25"))


def test_a_one_day_top_up_raises_the_daily_cap_on_that_day_only() -> None:
    settings = Settings(
        _env_file=None,
        llm_daily_cap_usd=5,
        llm_daily_cap_extra_usd=4.5,
        llm_daily_cap_extra_for="2026-12-06",
        timezone="America/New_York",
    )
    noon = dt.datetime(2026, 12, 6, 17, 0, tzinfo=dt.UTC)  # 12:00 in New York
    assert caps_from(settings, noon).daily_usd == Decimal("9.5")
    late = dt.datetime(2026, 12, 7, 4, 59, tzinfo=dt.UTC)  # still the 6th at 23:59 in New York
    assert caps_from(settings, late).daily_usd == Decimal("9.5")
    next_day = dt.datetime(2026, 12, 7, 5, 1, tzinfo=dt.UTC)  # past midnight there
    assert caps_from(settings, next_day).daily_usd == Decimal(5)  # gone by itself
    assert caps_from(Settings(_env_file=None, llm_daily_cap_usd=5), noon).daily_usd == Decimal(5)

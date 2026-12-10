from __future__ import annotations

import asyncio
import datetime as dt
from typing import Any

import pytest

from app.discovery.ruleset import Ruleset
from app.ingestion.ports import PersistOutcome, TargetWatermark
from app.ingestion.runner import IngestionRunner
from app.schemas.canonical import CanonicalPosting, RawPosting
from app.sources.base import SourceQuery
from app.sources.errors import SourceAuthError, SourcePayloadError, SourceUnavailable
from tests.unit.ingestion.fakes import (
    RULESET_KW,
    FakeFilteredPostingSink,
    FakeRunStore,
    FakeSource,
    FakeSourcePostingSink,
    make_raw,
)

RULESET = Ruleset(**RULESET_KW)
QUERY = SourceQuery(targets=["acme"])


def _runner(
    source: FakeSource,
    run_store: FakeRunStore,
    posting_sink: FakeSourcePostingSink,
    filtered_sink: FakeFilteredPostingSink,
    **kw: object,
) -> IngestionRunner:
    return IngestionRunner(
        source=source,
        ruleset=RULESET,
        posting_sink=posting_sink,
        filtered_sink=filtered_sink,
        run_store=run_store,
        fetch_retry_backoff=0.0,
        **kw,  # type: ignore[arg-type]
    )


async def test_all_relevant_postings_are_inserted(
    run_store: FakeRunStore,
    posting_sink: FakeSourcePostingSink,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    raws = [
        make_raw(id="1", title="Software Engineer", source_url="https://x/1"),
        make_raw(id="2", title="Backend Developer", source_url="https://x/2"),
    ]
    src = FakeSource(raws)
    result = await _runner(src, run_store, posting_sink, filtered_sink).run(QUERY)

    assert (result.fetched, result.matched, result.inserted) == (2, 2, 2)
    assert result.filtered_out == 0
    assert result.failed == 0
    assert result.status == "success"
    assert run_store.started == [("greenhouse", "scheduled")]
    assert run_store.finished[-1]["status"] == "success"
    assert run_store.finished[-1]["stats"]["inserted"] == 2


async def test_irrelevant_posting_goes_to_the_filtered_sink(
    run_store: FakeRunStore,
    posting_sink: FakeSourcePostingSink,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    raws = [
        make_raw(id="1", title="Senior Staff Engineer", source_url="https://x/1"),
        make_raw(id="2", title="Software Engineer", source_url="https://x/2"),
    ]
    result = await _runner(FakeSource(raws), run_store, posting_sink, filtered_sink).run(QUERY)

    assert result.filtered_out == 1
    assert result.matched == 1
    assert result.inserted == 1
    assert [k for k, _ in filtered_sink.recorded] == ["1"]
    assert "seniority_excluded" in filtered_sink.recorded[0][1]
    assert posting_sink.persisted == ["2"]


async def test_parse_failure_is_isolated(
    run_store: FakeRunStore,
    posting_sink: FakeSourcePostingSink,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    good = make_raw(id="1", title="Software Engineer", source_url="https://x/1")
    bad = make_raw(id="2", title="Software Engineer", source_url="https://x/2")
    src = FakeSource([bad, good], parse_map={"https://x/2": ValueError("bad json")})

    result = await _runner(src, run_store, posting_sink, filtered_sink).run(QUERY)

    assert result.failed == 1
    assert result.inserted == 1
    assert result.status == "partial"
    assert run_store.errors[0].stage == "parse"
    assert run_store.errors[0].error_type == "ValueError"
    assert run_store.finished[-1]["error_summary"] == "1 posting(s) skipped"


async def test_identity_failure_is_isolated(
    run_store: FakeRunStore,
    posting_sink: FakeSourcePostingSink,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    no_identity = CanonicalPosting(
        source_slug="greenhouse",
        source_job_id=None,
        url="not-a-url",
        company_name="Acme",
        title="Software Engineer",
    )
    raw = make_raw(id="x", source_url="https://x/1")
    src = FakeSource([raw], parse_map={"https://x/1": no_identity})

    result = await _runner(src, run_store, posting_sink, filtered_sink).run(QUERY)

    assert result.failed == 1
    assert run_store.errors[0].stage == "identity"


async def test_persist_failure_is_isolated(
    run_store: FakeRunStore,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    raws = [
        make_raw(id="1", title="Software Engineer", source_url="https://x/1"),
        make_raw(id="2", title="Software Engineer", source_url="https://x/2"),
    ]
    sink = FakeSourcePostingSink(raise_on={"1"})
    result = await _runner(FakeSource(raws), run_store, sink, filtered_sink).run(QUERY)

    assert result.failed == 1
    assert result.inserted == 1
    assert result.status == "partial"
    assert run_store.errors[0].stage == "persist"
    assert run_store.errors[0].source_ref == "1"


async def test_filtered_sink_failure_is_isolated(
    run_store: FakeRunStore,
    posting_sink: FakeSourcePostingSink,
) -> None:
    raw = make_raw(id="1", title="Senior Manager", source_url="https://x/1")
    filtered_sink = FakeFilteredPostingSink(raise_on={"1"})
    result = await _runner(FakeSource([raw]), run_store, posting_sink, filtered_sink).run(QUERY)

    assert result.filtered_out == 1
    assert result.failed == 1
    assert run_store.errors[0].stage == "persist"


async def test_insert_update_unchanged_counts(
    run_store: FakeRunStore,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    raws = [
        make_raw(id="1", title="Software Engineer", source_url="https://x/1"),
        make_raw(id="2", title="Software Engineer", source_url="https://x/2"),
        make_raw(id="3", title="Software Engineer", source_url="https://x/3"),
    ]
    sink = FakeSourcePostingSink(
        outcomes={
            "1": PersistOutcome.INSERTED,
            "2": PersistOutcome.UPDATED,
            "3": PersistOutcome.UNCHANGED,
        }
    )
    result = await _runner(FakeSource(raws), run_store, sink, filtered_sink).run(QUERY)

    assert (result.inserted, result.updated, result.unchanged) == (1, 1, 1)
    assert result.status == "success"


async def test_run_is_skipped_when_the_lock_is_held(
    posting_sink: FakeSourcePostingSink,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    store = FakeRunStore(lock_granted=False)
    src = FakeSource([make_raw()])
    result = await _runner(src, store, posting_sink, filtered_sink).run(QUERY)

    assert result.status == "skipped"
    assert result.run_id is None
    assert store.started == []
    assert store.finished == []
    assert src.fetch_calls == 0


async def test_fetch_retries_transient_failures_then_succeeds(
    run_store: FakeRunStore,
    posting_sink: FakeSourcePostingSink,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    src = FakeSource(
        [make_raw(id="1", title="Software Engineer", source_url="https://x/1")],
        fail_fetch_times=2,
        fetch_exc=SourceUnavailable("503"),
    )
    result = await _runner(src, run_store, posting_sink, filtered_sink, fetch_retry_attempts=3).run(
        QUERY
    )

    assert src.fetch_calls == 3
    assert result.status == "success"
    assert result.inserted == 1


async def test_fetch_auth_error_fails_the_run_without_retrying(
    run_store: FakeRunStore,
    posting_sink: FakeSourcePostingSink,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    src = FakeSource([], fail_fetch_times=1, fetch_exc=SourceAuthError("403"))
    result = await _runner(src, run_store, posting_sink, filtered_sink, fetch_retry_attempts=3).run(
        QUERY
    )

    assert src.fetch_calls == 1
    assert result.status == "failed"
    assert result.error_summary is not None
    assert "SourceAuthError" in result.error_summary
    assert run_store.errors[0].stage == "fetch"
    assert run_store.finished[-1]["status"] == "failed"


async def test_fetch_exhausts_retries_then_fails(
    run_store: FakeRunStore,
    posting_sink: FakeSourcePostingSink,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    src = FakeSource([], fail_fetch_times=9, fetch_exc=SourceUnavailable("503"))
    result = await _runner(src, run_store, posting_sink, filtered_sink, fetch_retry_attempts=3).run(
        QUERY
    )

    assert src.fetch_calls == 3
    assert result.status == "failed"


@pytest.mark.parametrize("attempts", [1, 2])
async def test_fetch_retry_attempt_count_is_honoured(
    attempts: int,
    run_store: FakeRunStore,
    posting_sink: FakeSourcePostingSink,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    src = FakeSource([], fail_fetch_times=9, fetch_exc=SourceUnavailable("503"))
    await _runner(src, run_store, posting_sink, filtered_sink, fetch_retry_attempts=attempts).run(
        QUERY
    )
    assert src.fetch_calls == attempts


# --- many targets: one dead board never fails the source ----------------------


class BoardsSource(FakeSource):
    """Each target answers with its own postings or its own error."""

    def __init__(self, boards: dict[str, list[RawPosting] | Exception]) -> None:
        super().__init__([])
        self.boards = boards
        self.queries: list[SourceQuery] = []
        self.in_flight = 0
        self.max_in_flight = 0

    async def fetch(self, query: Any) -> Any:
        self.queries.append(query)
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            await asyncio.sleep(0)  # let other targets start
            [target] = query.targets
            answer = self.boards[target]
            if isinstance(answer, Exception):
                raise answer
            for raw in answer:
                yield raw
        finally:
            self.in_flight -= 1


def _board(name: str, *titles: str) -> list[RawPosting]:
    return [
        make_raw(id=f"{name}-{i}", title=t, source_url=f"https://x/{name}/{i}")
        for i, t in enumerate(titles)
    ]


async def test_a_dead_board_is_one_error_and_the_rest_still_ingest(
    run_store: FakeRunStore,
    posting_sink: FakeSourcePostingSink,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    src = BoardsSource(
        {
            "alive": _board("alive", "Software Engineer"),
            "gone": SourcePayloadError("404 from https://boards-api.greenhouse.io/v1/boards/gone"),
            "also-alive": _board("also", "Backend Developer", "Senior Engineer"),
        }
    )
    result = await _runner(src, run_store, posting_sink, filtered_sink).run(
        SourceQuery(targets=["alive", "gone", "also-alive"])
    )

    assert result.status == "partial"
    assert (result.targets, result.targets_failed) == (3, 1)
    assert sorted(posting_sink.persisted) == ["alive-0", "also-0"]
    assert [k for k, _ in filtered_sink.recorded] == ["also-1"]
    assert [(e.stage, e.source_ref, e.error_type) for e in run_store.errors] == [
        ("fetch", "gone", "SourcePayloadError")
    ]
    assert result.error_summary == "1 of 3 target(s) failed to fetch (gone: SourcePayloadError)"
    assert run_store.finished[-1]["stats"]["targets_failed"] == 1


async def test_boards_not_started_before_the_deadline_wait_for_the_next_run(
    run_store: FakeRunStore,
    posting_sink: FakeSourcePostingSink,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    src = BoardsSource(
        {"a": _board("a", "Software Engineer"), "b": _board("b", "Backend Developer")}
    )
    now = dt.datetime(2026, 12, 10, 12, 0, tzinfo=dt.UTC)
    result = await _runner(
        src,
        run_store,
        posting_sink,
        filtered_sink,
        deadline=now - dt.timedelta(minutes=1),  # (already passed: the Mac slept through it)
        clock=lambda: now,
    ).run(SourceQuery(targets=["a", "b"]))

    assert result.status == "partial"
    assert (result.targets, result.targets_skipped, result.targets_failed) == (2, 2, 0)
    assert not posting_sink.persisted and run_store.targets == []  # nothing fetched, no mark moved
    assert result.error_summary == "2 of 2 target(s) not reached before the time limit (next run)"
    assert run_store.finished[-1]["stats"]["targets_skipped"] == 2


async def test_the_run_fails_only_when_every_board_failed(
    run_store: FakeRunStore,
    posting_sink: FakeSourcePostingSink,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    src = BoardsSource({f"b{i}": SourceAuthError("403") for i in range(5)})
    result = await _runner(src, run_store, posting_sink, filtered_sink).run(
        SourceQuery(targets=[f"b{i}" for i in range(5)])
    )
    assert result.status == "failed"
    assert result.error_summary is not None
    assert result.error_summary.endswith(
        "(b0: SourceAuthError, b1: SourceAuthError, b2: SourceAuthError, +2 more)"
    )


async def test_a_transient_board_is_retried_on_its_own(
    run_store: FakeRunStore,
    posting_sink: FakeSourcePostingSink,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    calls: dict[str, int] = {}

    class Flaky(BoardsSource):
        async def fetch(self, query: Any) -> Any:
            [target] = query.targets
            calls[target] = calls.get(target, 0) + 1
            if target == "flaky" and calls[target] == 1:
                raise SourceUnavailable("503")
            async for raw in super().fetch(query):
                yield raw

    src = Flaky({"flaky": _board("f", "Software Engineer"), "steady": _board("s", "Developer")})
    result = await _runner(src, run_store, posting_sink, filtered_sink).run(
        SourceQuery(targets=["flaky", "steady"])
    )
    assert result.status == "success"
    assert calls == {"flaky": 2, "steady": 1}
    assert sorted(posting_sink.persisted) == ["f-0", "s-0"]


async def test_boards_are_fetched_concurrently_but_bounded(
    run_store: FakeRunStore,
    posting_sink: FakeSourcePostingSink,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    src = BoardsSource({f"b{i}": _board(f"b{i}", "Software Engineer") for i in range(10)})
    result = await _runner(src, run_store, posting_sink, filtered_sink, target_concurrency=3).run(
        SourceQuery(targets=[f"b{i}" for i in range(10)])
    )
    assert result.status == "success"
    assert result.inserted == 10
    assert src.max_in_flight == 3


async def test_a_repeated_target_is_fetched_once(
    run_store: FakeRunStore,
    posting_sink: FakeSourcePostingSink,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    src = BoardsSource({"acme": _board("acme", "Software Engineer")})
    result = await _runner(src, run_store, posting_sink, filtered_sink).run(
        SourceQuery(targets=["acme", "acme"])
    )
    assert result.targets == 1
    assert len(src.queries) == 1


async def test_each_board_query_carries_the_rulesets_title_hint(
    run_store: FakeRunStore,
    posting_sink: FakeSourcePostingSink,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    src = BoardsSource({"acme": []})
    await _runner(src, run_store, posting_sink, filtered_sink).run(SourceQuery(targets=["acme"]))
    hint = src.queries[0].wanted_title
    assert hint is not None
    assert hint("Software Engineer") is True
    assert hint("Senior Software Engineer") is False
    assert hint("Recruiter") is False


# --- incremental runs: per-board watermarks (roadmap 1.5c) --------------------

NOW = dt.datetime(2026, 11, 26, 12, 0, tzinfo=dt.UTC)


def _mark(*, success_hours_ago: float = 4) -> TargetWatermark:
    return TargetWatermark(last_success_at=NOW - dt.timedelta(hours=success_hours_ago))


async def _run_one(
    run_store: FakeRunStore,
    posting_sink: FakeSourcePostingSink,
    filtered_sink: FakeFilteredPostingSink,
    boards: dict[str, list[RawPosting] | Exception],
    **kw: Any,
) -> tuple[BoardsSource, Any]:
    src = BoardsSource(boards)
    result = await _runner(
        src, run_store, posting_sink, filtered_sink, clock=lambda: NOW, **kw
    ).run(SourceQuery(targets=list(boards)))
    return src, result


async def test_a_board_with_no_watermark_gets_a_full_scan(
    run_store: FakeRunStore,
    posting_sink: FakeSourcePostingSink,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    src, result = await _run_one(
        run_store, posting_sink, filtered_sink, {"acme": _board("a", "Software Engineer")}
    )
    assert src.queries[0].since is None
    assert result.targets_incremental == 0
    assert run_store.targets == [
        {
            "target": "acme",
            "started_at": NOW,
            "ok": True,
            "full": True,
            "ruleset_version": RULESET.version,
            "error": None,
        }
    ]


async def test_a_recently_scanned_board_is_fetched_since_its_watermark_minus_an_hour(
    run_store: FakeRunStore,
    posting_sink: FakeSourcePostingSink,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    run_store.watermarks = {"acme": _mark(success_hours_ago=4)}
    src, result = await _run_one(run_store, posting_sink, filtered_sink, {"acme": []})
    assert src.queries[0].since == NOW - dt.timedelta(hours=5)
    assert result.targets_incremental == 1
    assert run_store.targets[0]["full"] is False
    assert result.as_stats()["targets_incremental"] == 1


async def test_a_board_that_has_only_ever_failed_gets_a_full_scan(
    run_store: FakeRunStore,
    posting_sink: FakeSourcePostingSink,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    run_store.watermarks = {"acme": TargetWatermark(last_success_at=None)}
    src, _ = await _run_one(run_store, posting_sink, filtered_sink, {"acme": []})
    assert src.queries[0].since is None
    assert run_store.targets[0]["full"] is True


async def test_an_old_watermark_still_means_incremental_never_a_periodic_rescan(
    run_store: FakeRunStore,
    posting_sink: FakeSourcePostingSink,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    # a week asleep: read back to the watermark, not the whole board
    run_store.watermarks = {"acme": _mark(success_hours_ago=24 * 7)}
    src, result = await _run_one(run_store, posting_sink, filtered_sink, {"acme": []})
    assert src.queries[0].since == NOW - dt.timedelta(days=7, hours=1)
    assert result.targets_incremental == 1


class KeyedBoardsSource(BoardsSource):
    seen_key_fields = ("_tenant", "externalPath")


async def test_a_watermarked_board_is_told_what_the_store_already_holds(
    run_store: FakeRunStore,
    posting_sink: FakeSourcePostingSink,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    run_store.watermarks = {"old": _mark()}
    run_store.known = {"acme|/job/1"}
    src = KeyedBoardsSource({"old": [], "brand-new": []})
    await _runner(src, run_store, posting_sink, filtered_sink, clock=lambda: NOW).run(
        SourceQuery(targets=["old", "brand-new"])
    )
    hints = {q.targets[0]: q.is_known for q in src.queries}
    assert hints["old"] is not None and hints["old"]("acme|/job/1") is True
    assert hints["old"]("acme|/job/2") is False
    assert hints["brand-new"] is None  # a first scan reads everything
    assert run_store.known_asked == [(src.slug, ("_tenant", "externalPath"))]


async def test_the_store_is_not_asked_without_key_fields_watermarks_or_in_full_mode(
    run_store: FakeRunStore,
    posting_sink: FakeSourcePostingSink,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    await _run_one(run_store, posting_sink, filtered_sink, {"acme": []})  # no key fields
    run_store.watermarks = {"acme": _mark()}
    await _run_one(run_store, posting_sink, filtered_sink, {"acme": []})
    src = KeyedBoardsSource({"acme": []})
    await _runner(src, run_store, posting_sink, filtered_sink, incremental=False).run(
        SourceQuery(targets=["acme"])
    )
    run_store.watermarks = {}
    await _runner(KeyedBoardsSource({"acme": []}), run_store, posting_sink, filtered_sink).run(
        SourceQuery(targets=["acme"])
    )
    assert run_store.known_asked == []


async def test_full_mode_ignores_watermarks(
    run_store: FakeRunStore,
    posting_sink: FakeSourcePostingSink,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    run_store.watermarks = {"acme": _mark()}
    src, result = await _run_one(
        run_store, posting_sink, filtered_sink, {"acme": []}, incremental=False
    )
    assert src.queries[0].since is None
    assert result.targets_incremental == 0


async def test_failed_boards_keep_their_old_watermark(
    run_store: FakeRunStore,
    filtered_sink: FakeFilteredPostingSink,
) -> None:
    posting_sink = FakeSourcePostingSink(raise_on={"b-0"})
    _, result = await _run_one(
        run_store,
        posting_sink,
        filtered_sink,
        {
            "fine": _board("f", "Software Engineer"),
            "down": SourceUnavailable("503"),
            "bad-posting": _board("b", "Software Engineer"),
        },
    )
    by_target = {t["target"]: t for t in run_store.targets}
    assert by_target["fine"]["ok"] is True
    assert by_target["down"]["ok"] is False
    assert by_target["down"]["error"] == "SourceUnavailable: 503"
    assert by_target["bad-posting"]["ok"] is False
    assert by_target["bad-posting"]["error"] == "1 posting(s) skipped"
    assert result.status == "partial"

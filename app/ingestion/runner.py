"""`IngestionRunner` - one scan of one source.

Orchestration only. It holds a `JobSource`, a `Ruleset`, and the three ports;
it owns the advisory lock, the retry-around-fetch, the relevance gate, the
per-posting failure isolation, and the run tally. It never sees a database
session - everything that persists goes through a sink.

A source has many targets (boards). Each target is fetched on its own, with its
own retries, `target_concurrency` at a time, and its postings are handled as
soon as it finishes. A target that fails is one `fetch` error on the run - the
run is `partial`, never `failed`, unless *every* target failed.

Incremental runs (roadmap 1.5c): each target's last successful fetch is its own
watermark, and it is fetched with `since = watermark - since_margin` plus
`is_known` (what the store already holds) so a paging adapter can stop at the
first page with nothing new. Only a
target that has never been fetched successfully gets a full scan - there is no
periodic re-scan, and a new ruleset judges new postings only (`incremental=False`,
the CLI's `--full`, re-reads everything on purpose). A target that fails, or
whose postings didn't all process, keeps its old watermark.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial

from app.core.logging import get_logger
from app.core.retry import async_retry_policy
from app.discovery.rules import title_could_match
from app.discovery.ruleset import Ruleset
from app.ingestion.pipeline import PipelineError, prepare
from app.ingestion.ports import (
    FilteredPostingSink,
    PersistOutcome,
    RunStore,
    SourcePostingSink,
    TargetWatermark,
)
from app.ingestion.results import IngestionRunResult, PostingError
from app.schemas.canonical import RawPosting
from app.sources.base import JobSource, SourceQuery
from app.sources.errors import SourceError, SourceUnavailable

log = get_logger("ingestion.runner")


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


@dataclass
class IngestionRunner:
    source: JobSource
    ruleset: Ruleset
    posting_sink: SourcePostingSink
    filtered_sink: FilteredPostingSink
    run_store: RunStore
    trigger: str = "scheduled"
    fetch_retry_attempts: int = 3
    fetch_retry_backoff: float = 1.0
    target_concurrency: int = 8
    incremental: bool = True
    # A wall-clock time limit (the Mac can sleep mid-run, which the monotonic clock of asyncio
    # does not count): a board not yet started when it passes is left for the next run - its
    # watermark is untouched, so nothing is lost, only delayed.
    deadline: dt.datetime | None = None
    # Workday ages are whole days and its cutoff rounds up, so a posting newer than
    # the watermark is always read; the margin only covers clock skew.
    since_margin: dt.timedelta = dt.timedelta(hours=1)
    clock: Callable[[], dt.datetime] = field(default=_utcnow)

    async def run(self, query: SourceQuery) -> IngestionRunResult:
        slug = self.source.slug
        result = IngestionRunResult(source_slug=slug)

        with self.run_store.source_lock(slug) as acquired:
            if not acquired:
                result.status = "skipped"
                log.info("ingestion.run.skipped", source=slug, reason="locked")
                return result

            run_id = self.run_store.start(source_slug=slug, trigger=self.trigger)
            result.run_id = run_id
            log.info("ingestion.run.started", source=slug, run_id=str(run_id), trigger=self.trigger)

            await self._fetch_and_handle(query, run_id, result)

            if result.targets and result.targets_failed == result.targets:
                result.status = "failed"
            elif result.failed or result.targets_failed or result.targets_skipped:
                result.status = "partial"
            else:
                result.status = "success"
            result.error_summary = _summary(result)
            self.run_store.finish(
                run_id,
                status=result.status,
                stats=result.as_stats(),
                error_summary=result.error_summary,
            )
            log.info(
                "ingestion.run.finished", source=slug, status=result.status, **result.as_stats()
            )

        return result

    async def _fetch_and_handle(
        self, query: SourceQuery, run_id: uuid.UUID, result: IngestionRunResult
    ) -> None:
        slug = self.source.slug
        wanted = partial(title_could_match, ruleset=self.ruleset)
        gate = asyncio.Semaphore(max(1, self.target_concurrency))
        targets = list(dict.fromkeys(query.targets))  # a repeated target is one board
        watermarks = self.run_store.target_watermarks(slug) if self.incremental else {}
        key_fields: tuple[str, ...] = getattr(self.source, "seen_key_fields", ())
        known = (
            self.run_store.known_keys(slug, key_fields)
            if self.incremental and key_fields and watermarks
            else set()
        )

        async def _one(
            target: str,
        ) -> tuple[str, dt.datetime, dt.datetime | None, list[RawPosting] | SourceError | None]:
            async with gate:
                started = self.clock()
                if self.deadline is not None and started >= self.deadline:
                    return target, started, None, None  # out of time: not even tried
                since = self._since(watermarks.get(target))
                try:
                    raws = await self._fetch(
                        SourceQuery(
                            targets=[target],
                            wanted_title=wanted,
                            since=since,
                            # a first (full) scan reads everything
                            is_known=known.__contains__ if since is not None else None,
                        )
                    )
                except SourceError as exc:
                    return target, started, since, exc
                return target, started, since, raws

        result.targets = len(targets)
        for finished in asyncio.as_completed([_one(t) for t in targets]):
            target, started, since, fetched = await finished
            if fetched is None:  # past the time limit: left for the next run, watermark untouched
                result.targets_skipped += 1
                continue
            if since is not None:
                result.targets_incremental += 1
            if isinstance(fetched, SourceError):
                result.targets_failed += 1
                error = PostingError("fetch", target, type(fetched).__name__, str(fetched))
                result.errors.append(error)
                self.run_store.record_error(run_id, error)
                self._record_target(target, started, since, error=f"{error.error_type}: {fetched}")
                log.warning(
                    "ingestion.target.fetch_failed",
                    source=slug,
                    target=target,
                    error=type(fetched).__name__,
                )
                continue
            failed_before = result.failed
            for raw in fetched:
                self._handle(raw, run_id, result)
            skipped = result.failed - failed_before
            self._record_target(
                target, started, since, error=f"{skipped} posting(s) skipped" if skipped else None
            )

    def _since(self, mark: TargetWatermark | None) -> dt.datetime | None:
        """The `since` hint for one target, or None for a full scan."""
        if mark is None or mark.last_success_at is None:
            return None
        return mark.last_success_at - self.since_margin

    def _record_target(
        self, target: str, started: dt.datetime, since: dt.datetime | None, *, error: str | None
    ) -> None:
        self.run_store.record_target(
            self.source.slug,
            target,
            started_at=started,
            ok=error is None,
            full=since is None,
            ruleset_version=self.ruleset.version,
            error=error,
        )

    async def _fetch(self, query: SourceQuery) -> list[RawPosting]:
        async def _collect() -> list[RawPosting]:
            return [raw async for raw in self.source.fetch(query)]

        retrying = async_retry_policy(
            retry_on=SourceUnavailable,
            max_attempts=self.fetch_retry_attempts,
            initial_backoff=self.fetch_retry_backoff,
            max_backoff=8.0,
        )
        return await retrying(_collect)

    def _handle(self, raw: RawPosting, run_id: uuid.UUID, result: IngestionRunResult) -> None:
        result.fetched += 1

        try:
            prepared = prepare(raw, self.source, self.ruleset)
        except PipelineError as exc:
            self._fail(
                run_id, result, PostingError(exc.stage, exc.source_ref, exc.error_type, str(exc))
            )
            return

        identity = prepared.identity

        if not prepared.verdict.matched:
            result.filtered_out += 1
            try:
                self.filtered_sink.record(
                    identity=identity,
                    posting=prepared.posting,
                    verdict=prepared.verdict,
                    raw_payload=raw.payload,
                )
            except Exception as exc:
                self._fail(
                    run_id,
                    result,
                    PostingError("persist", identity.dedup_key, type(exc).__name__, str(exc)),
                )
            return

        result.matched += 1
        try:
            outcome = self.posting_sink.persist(
                identity=identity,
                posting=prepared.posting,
                raw_payload=raw.payload,
                content_hash=prepared.content_hash,
                run_id=run_id,
            )
        except Exception as exc:
            self._fail(
                run_id,
                result,
                PostingError("persist", identity.dedup_key, type(exc).__name__, str(exc)),
            )
            return

        if outcome is PersistOutcome.INSERTED:
            result.inserted += 1
        elif outcome is PersistOutcome.UPDATED:
            result.updated += 1
        else:
            result.unchanged += 1

    def _fail(self, run_id: uuid.UUID, result: IngestionRunResult, error: PostingError) -> None:
        result.failed += 1
        result.errors.append(error)
        self.run_store.record_error(run_id, error)
        log.warning(
            "ingestion.posting.skipped",
            source=self.source.slug,
            stage=error.stage,
            ref=error.source_ref,
            error=error.error_type,
        )


def _summary(result: IngestionRunResult) -> str | None:
    parts = []
    if result.targets_failed:
        examples = sorted(
            f"{e.source_ref}: {e.error_type}" for e in result.errors if e.stage == "fetch"
        )
        more = f", +{len(examples) - 3} more" if len(examples) > 3 else ""
        parts.append(
            f"{result.targets_failed} of {result.targets} target(s) failed to fetch"
            f" ({', '.join(examples[:3])}{more})"
        )
    if result.targets_skipped:
        parts.append(
            f"{result.targets_skipped} of {result.targets} target(s) not reached before the"
            " time limit (next run)"
        )
    if result.failed:
        parts.append(f"{result.failed} posting(s) skipped")
    return "; ".join(parts) or None

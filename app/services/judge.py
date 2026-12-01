"""Run the resume judge over prepared packets (roadmap 2.5b).

For each packet that may still be applied to (`ready` / `review`) and has no
verdict under the current prompt and resumes, in the queue's order (fit x freshness):

1. Collapse the shortlist to distinct resume texts. One left -> `single`:
   the rules' pick stands, no call.
2. A posting with no text -> `no_posting`, no call.
3. A shortlisted resume that failed the contact-details check -> `not_sent`:
   nothing is sent (ADR-0014 addendum).
4. Otherwise one call through the AI port (`LLMClient`: cache, caps, ledger)
   with the posting excerpt and the redacted resumes -> `judged`, or `failed`
   when the call fails, is refused or its answer is unusable.

Each verdict is committed on its own: money spent is never lost to a later
failure. A spend cap stops the run (the rest wait for the next one), and so
do `max_consecutive_failures` failures in a row (the API is likely down).

Logs counts only. The verdicts' reasons talk about the resumes, so they stay
in the laptop's database (`application_packets.judge`).
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.db.repositories.application_packets import ApplicationPacketRepository, JudgeWork
from app.db.session import session_scope
from app.fit.excerpt import relevant_excerpt
from app.llm import LLMClient, ProviderError, SpendCapReached
from app.llm.pricing import estimate
from app.models.enums import JudgeStatus
from app.profile.resume_text import RedactedResume
from app.resume_choice.judge import (
    PROMPT_VERSION,
    JudgeAnswerError,
    JudgeRequest,
    distinct,
    judge_request,
    parse_verdict,
)

SessionFactory = Callable[[], AbstractContextManager[Session]]

log = get_logger(__name__)


def judge_version(resumes: Mapping[str, RedactedResume]) -> str:
    """The prompt version plus a digest of every resume text: a change to either re-judges."""
    digest = hashlib.sha256()
    for key in sorted(resumes):
        resume = resumes[key]
        digest.update(f"{key}\0{resume.text}\0{'|'.join(resume.problems)}\0".encode())
    return f"{PROMPT_VERSION}+{digest.hexdigest()[:12]}"


@dataclass(frozen=True)
class Change:
    """A posting where the judge chose differently from the rules."""

    job_id: uuid.UUID
    title: str
    rules_pick: str
    judge_pick: str
    scores: dict[str, int]


@dataclass
class JudgeReport:
    statuses: dict[str, int] = field(default_factory=dict)
    cached: int = 0  # judged from the response cache, free
    cost_usd: Decimal = Decimal(0)
    agreed: int = 0  # judged, and the judge kept the rules' pick
    changes: list[Change] = field(default_factory=list)
    stopped: str | None = None  # why the run ended before its limit

    def count(self, status: JudgeStatus) -> None:
        self.statuses[status.value] = self.statuses.get(status.value, 0) + 1

    @property
    def total(self) -> int:
        return sum(self.statuses.values())

    def as_dict(self) -> dict[str, object]:
        return {
            "statuses": dict(self.statuses),
            "cached": self.cached,
            "cost_usd": str(self.cost_usd),
            "agreed": self.agreed,
            "changed": len(self.changes),
            "stopped": self.stopped,
        }


@dataclass
class JudgePlan:
    """What a run would do, without calling anything."""

    statuses: dict[str, int] = field(default_factory=dict)  # "judged" = would call
    upper_bound_usd: Decimal = Decimal(0)


@dataclass(frozen=True)
class _Decision:
    status: JudgeStatus
    resume: str | None
    details: dict[str, Any]
    call: JudgeRequest | None = None


class JudgeService:
    def __init__(
        self,
        resumes: Mapping[str, RedactedResume],
        client: LLMClient | None = None,
        *,
        session_factory: SessionFactory = session_scope,
        max_consecutive_failures: int = 3,
    ) -> None:
        self._resumes = dict(resumes)
        self._client = client
        self._session_factory = session_factory
        self._max_failures = max_consecutive_failures
        self.version = judge_version(resumes)

    # --- deciding what to do with one packet ---------------------------------------

    def _decide(self, work: JudgeWork) -> _Decision:
        missing = [key for key in work.shortlist if key not in self._resumes]
        if missing:
            problems = {key: ["no resume for this area"] for key in missing}
            return _Decision(JudgeStatus.NOT_SENT, None, {"problems": problems})
        texts = {key: self._resumes[key].text for key in work.shortlist}
        candidates = distinct(work.shortlist, texts)
        if len(candidates) < 2:
            return _Decision(JudgeStatus.SINGLE, work.resume_key, {"distinct": [work.resume_key]})
        keys = [c.key for c in candidates]
        unsafe = {key: list(self._resumes[key].problems) for key in keys}
        if any(unsafe.values()):
            problems = {key: found for key, found in unsafe.items() if found}
            return _Decision(JudgeStatus.NOT_SENT, None, {"problems": problems})
        excerpt = relevant_excerpt(work.description)
        if not excerpt.text:
            return _Decision(JudgeStatus.NO_POSTING, work.resume_key, {"distinct": keys})
        call = judge_request(work.title, excerpt.text, candidates)
        return _Decision(JudgeStatus.JUDGED, None, {"distinct": keys}, call)

    # --- runs ------------------------------------------------------------------------

    def _work(self, limit: int, retry_failed: bool) -> list[JudgeWork]:
        with self._session_factory() as session:
            repo = ApplicationPacketRepository(session)
            return repo.to_judge(self.version, limit=limit, retry_failed=retry_failed)

    def plan(self, *, limit: int, retry_failed: bool = False) -> JudgePlan:
        plan = JudgePlan()
        for work in self._work(limit, retry_failed):
            decision = self._decide(work)
            status = decision.status.value
            plan.statuses[status] = plan.statuses.get(status, 0) + 1
            if decision.call is not None:
                plan.upper_bound_usd += estimate(decision.call.request, batch=False)
        return plan

    def run(self, *, limit: int, retry_failed: bool = False) -> JudgeReport:
        if self._client is None:
            raise RuntimeError("JudgeService.run needs an LLMClient")
        report = JudgeReport()
        failures = 0
        for work in self._work(limit, retry_failed):
            decision = self._decide(work)
            if decision.call is not None:
                try:
                    decision = self._judge(work, decision, report)
                except SpendCapReached as exc:
                    report.stopped = str(exc)
                    break
            failures = failures + 1 if decision.status is JudgeStatus.FAILED else 0
            self._store(work.job_id, decision)
            report.count(decision.status)
            if failures >= self._max_failures:
                report.stopped = f"{failures} calls failed in a row"
                break
        log.info("judge.done", **report.as_dict())
        return report

    def _judge(self, work: JudgeWork, decision: _Decision, report: JudgeReport) -> _Decision:
        assert decision.call is not None and self._client is not None
        call = decision.call
        details: dict[str, Any] = {**decision.details, "labels": call.labels}
        try:
            response = self._client.complete(call.request, job_id=work.job_id)
        except ProviderError as exc:
            return _Decision(JudgeStatus.FAILED, None, {**details, "error": str(exc)[:500]})
        report.cost_usd += response.cost_usd
        report.cached += response.cached
        details |= {"model": response.model, "cost_usd": str(response.cost_usd)}
        if not response.ok:
            error = response.error or response.outcome.value
            return _Decision(JudgeStatus.FAILED, None, {**details, "error": error[:500]})
        try:
            verdict = parse_verdict(response.text, call.labels, work.resume_key)
        except JudgeAnswerError as exc:
            return _Decision(JudgeStatus.FAILED, None, {**details, "error": str(exc)})
        if verdict.winner == work.resume_key:
            report.agreed += 1
        else:
            report.changes.append(
                Change(work.job_id, work.title, work.resume_key, verdict.winner, verdict.scores)
            )
        return _Decision(JudgeStatus.JUDGED, verdict.winner, details | verdict.as_dict())

    def _store(self, job_id: uuid.UUID, decision: _Decision) -> None:
        with self._session_factory() as session:
            ApplicationPacketRepository(session).record_judgement(
                job_id,
                status=decision.status,
                resume=decision.resume,
                details=decision.details,
                version=self.version,
            )

    def counts(self) -> dict[str, int]:
        with self._session_factory() as session:
            return ApplicationPacketRepository(session).judge_counts(self.version)

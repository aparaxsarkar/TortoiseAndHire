"""Is Haiku good enough as the resume judge? (roadmap 2.8)

1. `sample(n)` - draw the test set once from packets with two or more
   shortlisted resumes, spread evenly over which resumes they are (round-robin
   across e.g. ml+research+sde, cv+sde, ml+sde, ...), in a fixed pseudo-random
   order. No AI. Each shortlisted resume is its own option - `sde` and `ml` too,
   though they are one file today (2026-12-01): when they're tailored apart the
   same labels still hold, and the postings whose resumes are one file now
   (skipped by today's runs) start to count.
2. I label it on the review page's Label tab: the resume I'd send, or "either"
   (`label`). The judge's and the rules' picks are not shown there.
3. `run(runs, models)` - for every labelled posting, the judge's exact request
   (the same prompt, resumes - contact details removed - and posting excerpt as
   `make judge`), sent `runs` times to each model with the response cache off,
   each answer read by `parse_verdict`. Scored by `app.resume_choice.evaluation`.

Sonnet runs at the judge's effort (low), so the comparison is the model alone.
A spend cap stops the run; what was done is still scored.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import TortoiseError
from app.core.logging import get_logger
from app.db.repositories.judge_eval import Candidate, JudgeEvalRepository, LabelItem
from app.db.session import session_scope
from app.fit.excerpt import relevant_excerpt
from app.llm import LLMClient, ProviderError, SpendCapReached
from app.llm.pricing import estimate
from app.llm.routes import HAIKU, SONNET, route
from app.llm.types import LLMRequest, Purpose
from app.profile.model import RESUME_KEYS
from app.profile.resume_text import RedactedResume
from app.resume_choice.evaluation import EITHER as EITHER
from app.resume_choice.evaluation import (
    Case,
    ModelScore,
    Run,
    canonical,
    disagreements,
    rules_agreement,
    score,
    verdict,
)
from app.resume_choice.judge import JudgeAnswerError, distinct, judge_request, parse_verdict

SessionFactory = Callable[[], AbstractContextManager[Session]]

log = get_logger(__name__)

MODELS = (HAIKU, SONNET)


class LabelError(TortoiseError):
    """A label the test set can't take."""


@dataclass(frozen=True)
class LabelCard:
    """One posting on the Label tab - no judge's or rules' pick, so they can't sway me."""

    job_id: uuid.UUID
    company: str
    title: str
    location: str | None
    excerpt: str
    options: list[str]  # resume keys, in a fixed order (never the rules' order)
    choice: str | None
    same_file: list[str]  # notes like "sde and ml are the same file today"


@dataclass(frozen=True)
class _Job:
    item: LabelItem
    request: LLMRequest
    labels: dict[str, str]  # A/B/C -> resume key
    canon: dict[str, str]


@dataclass
class EvalReport:
    cases: list[Case] = field(default_factory=list)
    scores: dict[str, ModelScore] = field(default_factory=dict)
    rules_agreement: float = 0.0
    cost_usd: dict[str, Decimal] = field(default_factory=dict)
    skipped: int = 0  # labelled, but its resumes are one file today (e.g. sde + ml)
    stopped: str | None = None
    passes: bool | None = None
    reasons: list[str] = field(default_factory=list)
    reasons_by_job: dict[str, dict[str, list[dict[str, Any]]]] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        """Everything, for the private folder (the judge's reasons quote the resumes)."""
        return {
            "passes": self.passes,
            "reasons": self.reasons,
            "rules_agreement": self.rules_agreement,
            "cost_usd": {m: str(c) for m, c in self.cost_usd.items()},
            "skipped": self.skipped,
            "stopped": self.stopped,
            "scores": {m: s.__dict__ for m, s in self.scores.items()},
            "cases": [
                {
                    "job_id": str(c.job_id),
                    "company": c.company,
                    "title": c.title,
                    "choice": c.choice,
                    "rules_pick": c.rules_pick,
                    "runs": {
                        m: [{"winner": r.winner, "scores": dict(r.scores)} for r in runs]
                        for m, runs in c.runs.items()
                    },
                    "reasons": self.reasons_by_job.get(str(c.job_id), {}),
                }
                for c in self.cases
            ],
        }


def aliases(resumes: Mapping[str, RedactedResume]) -> dict[str, str]:
    """How to name each resume on the page: keys with the same text are one file."""
    canon = canonical({k: r.text for k, r in resumes.items()})
    groups: dict[str, list[str]] = {}
    for key, first in canon.items():
        groups.setdefault(first, []).append(key)
    return {key: " / ".join(groups[canon[key]]) for key in canon}


class JudgeEvalService:
    def __init__(
        self,
        resumes: Mapping[str, RedactedResume],
        client: LLMClient | None = None,
        *,
        session_factory: SessionFactory = session_scope,
        clock: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
        concurrency: int = 4,
    ) -> None:
        self._resumes = dict(resumes)
        self._client = client
        self._session_factory = session_factory
        self._clock = clock
        self._concurrency = concurrency
        self.aliases = aliases(self._resumes)

    # --- the test set ------------------------------------------------------------

    def sample(self, n: int) -> int:
        """Add up to `n` postings to the test set, spread across resume pairs. No AI."""
        with self._session_factory() as session:
            repo = JudgeEvalRepository(session)
            groups: dict[tuple[str, ...], list[Candidate]] = {}
            for c in repo.candidates():
                groups.setdefault(tuple(sorted(c.options)), []).append(c)
            picked: list[Candidate] = []
            queues = list(groups.values())
            while len(picked) < n and any(queues):
                for queue in queues:
                    if queue and len(picked) < n:
                        picked.append(queue.pop(0))
            return repo.add(picked)

    def items(self) -> list[LabelItem]:
        with self._session_factory() as session:
            return JudgeEvalRepository(session).items()

    def _same_file(self, keys: Sequence[str]) -> list[str]:
        groups: dict[str, list[str]] = {}
        for key in keys:
            groups.setdefault(self.aliases.get(key, key), []).append(key)
        return [
            f"{' and '.join(g)} are the same file today - pick the one you'd send once "
            "they're tailored apart"
            for g in groups.values()
            if len(g) > 1
        ]

    def cards(self) -> list[LabelCard]:
        order: dict[str, int] = {k: n for n, k in enumerate(RESUME_KEYS)}
        cards = []
        for i in self.items():
            options = sorted(i.options, key=lambda k: (order.get(k, len(order)), k))
            cards.append(
                LabelCard(
                    job_id=i.job_id,
                    company=i.company,
                    title=i.title,
                    location=i.location,
                    excerpt=relevant_excerpt(i.description).text if i.description else "",
                    options=options,
                    choice=i.choice,
                    same_file=self._same_file(options),
                )
            )
        return cards

    def resample(self, n: int) -> int:
        """Draw the test set again - only while nothing in it is labelled. Returns its size."""
        with self._session_factory() as session:
            repo = JudgeEvalRepository(session)
            if repo.items() and not repo.clear_unlabelled():
                raise LabelError("the test set has labels - it can't be redrawn")
        self.sample(n)
        return len(self.items())

    def progress(self) -> tuple[int, int]:
        items = self.items()
        return sum(1 for i in items if i.choice is not None), len(items)

    def label(self, job_id: uuid.UUID, choice: str | None) -> None:
        """My pick for one posting: one of its options, EITHER, or None to clear it."""
        with self._session_factory() as session:
            repo = JudgeEvalRepository(session)
            options = repo.options(job_id)
            if options is None:
                raise LabelError("no such posting in the test set")
            if choice is not None and choice != EITHER and choice not in options:
                raise LabelError("not one of this posting's resumes")
            repo.set_choice(job_id, choice, self._clock() if choice is not None else None)
        log.info("judge_eval.label", job_id=str(job_id), labelled=choice is not None)

    # --- the evaluation ------------------------------------------------------------

    def _jobs(self, report: EvalReport, *, unlabelled: bool = False) -> list[_Job]:
        texts = {k: r.text for k, r in self._resumes.items()}
        canon = canonical(texts)
        jobs = []
        for item in self.items():
            if item.choice is None and not unlabelled:
                continue
            missing = [k for k in item.shortlist if k not in self._resumes]
            unsafe = [k for k in item.shortlist if k in self._resumes and not self._resumes[k].safe]
            candidates = (
                distinct(item.shortlist, {k: texts[k] for k in item.shortlist})
                if not missing
                else ()
            )
            excerpt = relevant_excerpt(item.description).text
            if missing or unsafe or len(candidates) < 2 or not excerpt:
                report.skipped += 1
                continue
            call = judge_request(item.title, excerpt, candidates)
            jobs.append(_Job(item, call.request, dict(call.labels), canon))
        return jobs

    @staticmethod
    def _for(request: LLMRequest, model: str) -> LLMRequest:
        effort = route(Purpose.JUDGE).effort
        return replace(request, model=model, effort=effort)

    def plan(
        self, *, runs: int = 3, models: Sequence[str] = MODELS, everything: bool = False
    ) -> tuple[int, Decimal]:
        """(postings to judge, an upper bound on the cost) - the labelled ones, or all."""
        jobs = self._jobs(EvalReport(), unlabelled=everything)
        bound = sum(
            (estimate(self._for(j.request, m), batch=False) for j in jobs for m in models),
            Decimal(0),
        )
        return len(jobs), bound * runs

    def _one(self, job: _Job, model: str) -> tuple[Run, Decimal, list[dict[str, Any]]]:
        assert self._client is not None
        try:
            response = self._client.complete(
                self._for(job.request, model), job_id=job.item.job_id, use_cache=False
            )
        except ProviderError:
            return Run(None), Decimal(0), []
        if not response.ok:
            return Run(None), response.cost_usd, []
        try:
            v = parse_verdict(response.text, job.labels, job.item.rules_pick)
        except JudgeAnswerError:
            return Run(None), response.cost_usd, []
        scores: dict[str, int] = {}
        for key, s in v.scores.items():
            scores[job.canon.get(key, key)] = s
        reasons = [{"resume": k, "score": v.scores[k], "reason": v.reasons[k]} for k in v.scores]
        return Run(job.canon.get(v.winner, v.winner), scores), response.cost_usd, reasons

    def run(self, *, runs: int = 3, models: Sequence[str] = MODELS) -> EvalReport:
        if self._client is None:
            raise RuntimeError("JudgeEvalService.run needs an LLMClient")
        report = EvalReport()
        jobs = self._jobs(report)
        results: dict[tuple[int, str], list[Run]] = {}
        work = [(i, m) for i, _ in enumerate(jobs) for m in models for _ in range(runs)]
        with ThreadPoolExecutor(max_workers=self._concurrency) as pool:
            futures = [(i, m, pool.submit(self._one, jobs[i], m)) for i, m in work]
            for i, m, future in futures:
                try:
                    run, cost, reasons = future.result()
                except SpendCapReached as exc:
                    report.stopped = report.stopped or str(exc)
                    continue
                results.setdefault((i, m), []).append(run)
                report.cost_usd[m] = report.cost_usd.get(m, Decimal(0)) + cost
                if reasons:
                    job_reasons = report.reasons_by_job.setdefault(str(jobs[i].item.job_id), {})
                    job_reasons.setdefault(m, []).append({"winner": run.winner, "scores": reasons})
        for i, job in enumerate(jobs):
            item = job.item
            choice = item.choice if item.choice == EITHER else job.canon.get(item.choice or "", "")
            report.cases.append(
                Case(
                    job_id=item.job_id,
                    company=item.company,
                    title=item.title,
                    choice=choice or EITHER,
                    rules_pick=job.canon.get(item.rules_pick, item.rules_pick),
                    runs={m: results.get((i, m), []) for m in models},
                )
            )
        report.scores = {m: score(report.cases, m) for m in models}
        report.rules_agreement = rules_agreement(report.cases)
        if HAIKU in report.scores and SONNET in report.scores:
            report.passes, report.reasons = verdict(report.scores[HAIKU], report.scores[SONNET])
        log.info(
            "judge_eval.done",
            cases=len(report.cases),
            skipped=report.skipped,
            stopped=report.stopped,
            passes=report.passes,
        )
        return report

    @staticmethod
    def disagreements(report: EvalReport, model: str) -> list[Case]:
        return disagreements(report.cases, model)

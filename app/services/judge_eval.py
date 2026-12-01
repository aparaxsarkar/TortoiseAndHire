"""Is Haiku good enough as the resume judge? (roadmap 2.8)

1. `sample(n)` - draw the test set once from packets with two or more
   shortlisted resumes, spread evenly over which resumes they are (round-robin
   across e.g. ml+research+sde, cv+sde, ml+sde, ...), in a fixed pseudo-random
   order. No AI.
2. I label it on the review page's Label tab: the resume I'd send - any of the
   four, not only the shortlisted ones (a research-engineer role may shortlist
   `sde` + `ml` while I'd send `research`) - "either", or "data science / quant -
   no resume yet" for roles that need a resume I haven't made (`label`). `sde` and
   `ml` are separate choices though they are one file today (2026-12-01): when
   they're tailored apart the same labels still hold. The judge's and the rules'
   picks are not shown there.
3. `run(runs, models)` - for every labelled posting, the judge's exact request
   (the same prompt, resumes - contact details removed - and posting excerpt as
   `make judge`), sent `runs` times to each model with the response cache off,
   each answer read by `parse_verdict`. Scored by `app.resume_choice.evaluation`:
   a model is scored only where my pick was among the resumes it saw; how often
   the shortlist left my pick out is reported on its own. Postings whose resumes
   are one file today (`sde` + `ml`) wait: no call, but they count for that.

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
from app.resume_choice.evaluation import NO_RESUME as NO_RESUME
from app.resume_choice.evaluation import (
    Case,
    ModelScore,
    Run,
    canonical,
    disagreements,
    looks_like,
    misses,
    needing_new,
    rules_agreement,
    score,
    shortlist_recall,
    suspects,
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
    options: list[str]  # all the resumes, in a fixed order (never the rules' order)
    choice: str | None
    hint: str | None  # "quant" / "data_science" when the title says so


@dataclass(frozen=True)
class _Job:
    item: LabelItem
    request: LLMRequest
    labels: dict[str, str]  # A/B/C -> resume key
    canon: dict[str, str]
    candidates: frozenset[str]  # canonical keys the judge sees


@dataclass(frozen=True)
class _Waiting:
    """Labelled, but its shortlisted resumes are one file today: nothing to judge yet."""

    item: LabelItem
    canon: dict[str, str]
    candidates: frozenset[str]


@dataclass
class EvalReport:
    cases: list[Case] = field(default_factory=list)
    scores: dict[str, ModelScore] = field(default_factory=dict)
    rules_agreement: float = 0.0
    cost_usd: dict[str, Decimal] = field(default_factory=dict)
    skipped: int = 0  # labelled, but unusable: a resume missing or unsafe, or no posting text
    waiting: int = 0  # labelled, but its resumes are one file today (e.g. sde + ml)
    shortlist_hits: int = 0  # labelled with a preference, shortlist held my pick...
    shortlist_total: int = 0  # ...of this many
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
            "waiting": self.waiting,
            "needs_a_new_resume": {
                kind: [str(c.job_id) for c in found]
                for kind, found in needing_new(self.cases).items()
            },
            "shortlist_recall": [self.shortlist_hits, self.shortlist_total],
            "stopped": self.stopped,
            "scores": {m: s.__dict__ for m, s in self.scores.items()},
            "cases": [
                {
                    "job_id": str(c.job_id),
                    "company": c.company,
                    "title": c.title,
                    "choice": c.choice,
                    "rules_pick": c.rules_pick,
                    "shortlist": sorted(c.candidates) if c.candidates is not None else None,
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

    def notes(self) -> list[str]:
        """Things to know before labelling: resumes that are one file today."""
        groups: dict[str, list[str]] = {}
        for key in RESUME_KEYS:
            if key in self.aliases:
                groups.setdefault(self.aliases[key], []).append(key)
        return [
            f"{' and '.join(g)} are the same file today. Pick the one you'd send once "
            "they're tailored apart - the label will still hold."
            for g in groups.values()
            if len(g) > 1
        ]

    def cards(self) -> list[LabelCard]:
        return [
            LabelCard(
                job_id=i.job_id,
                company=i.company,
                title=i.title,
                location=i.location,
                excerpt=relevant_excerpt(i.description).text if i.description else "",
                options=list(RESUME_KEYS),
                choice=i.choice,
                hint=looks_like(i.title),
            )
            for i in self.items()
        ]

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
        """My pick for one posting: any of the resumes, EITHER, or None to clear it."""
        with self._session_factory() as session:
            repo = JudgeEvalRepository(session)
            if repo.options(job_id) is None:
                raise LabelError("no such posting in the test set")
            allowed = {*RESUME_KEYS, EITHER, *NO_RESUME}
            if choice is not None and choice not in allowed:
                raise LabelError("not one of the resumes")
            repo.set_choice(job_id, choice, self._clock() if choice is not None else None)
        log.info("judge_eval.label", job_id=str(job_id), labelled=choice is not None)

    # --- the evaluation ------------------------------------------------------------

    def _prepare(
        self, report: EvalReport, *, unlabelled: bool = False
    ) -> tuple[list[_Job], list[_Waiting]]:
        """Labelled postings: to judge now, and those waiting on their resumes to differ."""
        texts = {k: r.text for k, r in self._resumes.items()}
        canon = canonical(texts)
        jobs: list[_Job] = []
        waiting: list[_Waiting] = []
        for item in self.items():
            if item.choice is None and not unlabelled:
                continue
            missing = [k for k in item.shortlist if k not in self._resumes]
            unsafe = [k for k in item.shortlist if k in self._resumes and not self._resumes[k].safe]
            if missing or unsafe:
                report.skipped += 1
                continue
            candidates = distinct(item.shortlist, {k: texts[k] for k in item.shortlist})
            seen = frozenset(canon[c.key] for c in candidates)
            if len(candidates) < 2:
                waiting.append(_Waiting(item, canon, seen))
                continue
            excerpt = relevant_excerpt(item.description).text
            if not excerpt:
                report.skipped += 1
                continue
            call = judge_request(item.title, excerpt, candidates)
            jobs.append(_Job(item, call.request, dict(call.labels), canon, seen))
        return jobs, waiting

    def _jobs(self, report: EvalReport, *, unlabelled: bool = False) -> list[_Job]:
        return self._prepare(report, unlabelled=unlabelled)[0]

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
        jobs, waiting = self._prepare(report)
        report.waiting = len(waiting)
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
        everything: list[tuple[LabelItem, dict[str, str], frozenset[str], int | None]] = [
            (j.item, j.canon, j.candidates, i) for i, j in enumerate(jobs)
        ]
        everything += [(w.item, w.canon, w.candidates, None) for w in waiting]
        for item, canon, seen, index in everything:
            keep = item.choice in (EITHER, *NO_RESUME)
            choice = item.choice if keep else canon.get(item.choice or "", "")
            report.cases.append(
                Case(
                    job_id=item.job_id,
                    company=item.company,
                    title=item.title,
                    choice=choice or EITHER,
                    rules_pick=canon.get(item.rules_pick, item.rules_pick),
                    runs={} if index is None else {m: results.get((index, m), []) for m in models},
                    candidates=seen,
                )
            )
        report.scores = {m: score(report.cases, m) for m in models}
        report.rules_agreement = rules_agreement(report.cases)
        report.shortlist_hits, report.shortlist_total = shortlist_recall(report.cases)
        if HAIKU in report.scores and SONNET in report.scores:
            report.passes, report.reasons = verdict(report.scores[HAIKU], report.scores[SONNET])
        log.info(
            "judge_eval.done",
            cases=len(report.cases),
            skipped=report.skipped,
            waiting=report.waiting,
            stopped=report.stopped,
            passes=report.passes,
        )
        return report

    @staticmethod
    def disagreements(report: EvalReport, model: str) -> list[Case]:
        return disagreements(report.cases, model)

    @staticmethod
    def misses(report: EvalReport) -> list[Case]:
        return misses(report.cases)

    @staticmethod
    def needing_new(report: EvalReport) -> dict[str, list[Case]]:
        return needing_new(report.cases)

    @staticmethod
    def suspects(report: EvalReport) -> list[Case]:
        return suspects(report.cases)

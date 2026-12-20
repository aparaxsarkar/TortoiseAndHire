"""Read application forms ahead and draft their open questions (roadmap 2.6).

Two steps, each limited per run, in the queue's order (fit x freshness):

1. `fetch_forms(limit)` - for Greenhouse packets that may still be applied to
   (`ready` / `review`) and have no stored form: read the form's questions
   from Greenhouse's public API (`fetch_form`), classify each one
   (`app.drafting.questions`) and store them (`application_forms`).
2. `run(limit)` - for packets with a stored form and questions to draft
   (essays; cover letters are the cover pipeline's, 3.9b):
   - the resume is the rules' pick (`resume_key`) - the AI judge's pick is off
     (`app.resume_choice.policy`, 2.8); with `use_judge` it is the judge's
     (`judged_resume`) and a packet the judge hasn't seen yet waits for it. A
     resume that failed its contact-details check is never sent (ADR-0014
     addendum);
   - the candidate's own notes (`about-me.md`, addendum of 2026-11-30), when
     there are any, go with every call - they hold the motives and reasons a
     resume doesn't; notes that fail the contact check stop the service;
   - one drafting call, one fact-check call and the grounding test in code;
     answers with something unsupported or too long get one revision call
     and a second fact-check (`app.drafting.answers`); each answer is stored
     as `ok`, `review` or `failed` with what was found, before and after.

Each posting's answers commit on their own. A spend cap stops the run (a
draft already made is stored as `review`, unchecked); so do
`max_consecutive_failures` failed drafts in a row. A question that already has
a draft is left alone (`retry_failed` redoes failed ones; `redraft` redoes every
answer made with other prompts or other notes - `version()` holds both). Logs counts only -
the answers come from the resume and stay in the laptop's database.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol

from sqlalchemy.orm import Session

from app.core.aio import run_sync
from app.core.logging import get_logger
from app.db.repositories.drafts import DraftRepository, DraftRow, DraftWork, FormTarget
from app.db.session import session_scope
from app.drafting.answers import (
    CHECK_VERSION,
    DRAFT_VERSION,
    AnswerStatus,
    Claim,
    DraftAnswerError,
    Grounded,
    Posting,
    check_request,
    draft_request,
    ground,
    parse_check,
    parse_draft,
    parse_verdicts,
    revise_request,
)
from app.drafting.questions import (
    CLASSIFIER_VERSION,
    Classified,
    classify,
    in_its_box,
    to_draft,
)
from app.fit.excerpt import relevant_excerpt
from app.llm import LLMClient, LLMResponse, ProviderError, SpendCapReached
from app.llm.pricing import estimate
from app.profile.resume_text import RedactedResume
from app.resume_choice.policy import USE_JUDGE
from app.schemas.forms import FormQuestion
from app.sources.greenhouse import FORM_READER_VERSION

SessionFactory = Callable[[], AbstractContextManager[Session]]

# which version of each ATS's form reader is current: a stored form read by an older one is read
# again (a reader that learns to see more of a page must not leave the old forms short)
READER_VERSIONS = {"greenhouse": FORM_READER_VERSION}


class FormSource(Protocol):
    """Reads a posting's form (`GreenhouseSource`, `LeverSource`, `AshbySource`); opened and
    closed once per fetch run."""

    async def fetch_form(self, token: str, job_id: str) -> list[FormQuestion]: ...

    async def aclose(self) -> None: ...


log = get_logger(__name__)

VERSION = f"{DRAFT_VERSION}/{CHECK_VERSION}"


def version(notes: RedactedResume | None) -> str:
    """What a stored answer was made with: the prompts, and which notes (a digest)."""
    if notes is None:
        return VERSION
    return f"{VERSION}/notes-{hashlib.sha256(notes.text.encode()).hexdigest()[:8]}"


# The judge's verdicts that name a resume to draft with ("failed": the rules' pick).
_JUDGED = {"judged", "single", "no_posting", "failed"}


@dataclass
class FetchReport:
    fetched: int = 0
    failed: int = 0
    with_drafts: int = 0  # forms with at least one question drafted by default


@dataclass
class _Job:
    work: DraftWork
    resume_key: str
    resume: RedactedResume
    questions: list[Classified]


@dataclass
class DraftPlan:
    jobs: int = 0
    questions: int = 0
    waiting_for_judge: int = 0
    not_sent: int = 0
    upper_bound_usd: Decimal = Decimal(0)


@dataclass(frozen=True)
class JobSummary:
    job_id: uuid.UUID
    title: str
    company: str
    statuses: dict[str, int]


@dataclass
class DraftReport:
    jobs: list[JobSummary] = field(default_factory=list)
    answers: dict[str, int] = field(default_factory=dict)
    cost_usd: Decimal = Decimal(0)
    cached: int = 0
    waiting_for_judge: int = 0
    not_sent: int = 0
    stopped: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "jobs": len(self.jobs),
            "answers": dict(self.answers),
            "cost_usd": str(self.cost_usd),
            "cached": self.cached,
            "waiting_for_judge": self.waiting_for_judge,
            "not_sent": self.not_sent,
            "stopped": self.stopped,
        }


def _question_fields(stored: Mapping[str, Any]) -> dict[str, Any]:
    """A stored question without the classifier's own columns."""
    return {k: v for k, v in stored.items() if k not in ("kind", "max_words", "max_chars")}


def stored_question(c: Classified) -> dict[str, Any]:
    return {
        **c.question.model_dump(mode="json"),
        "kind": c.kind.value,
        "max_words": c.max_words,
        "max_chars": c.max_chars,
    }


def _outgrows_its_box(c: Classified, work: DraftWork) -> bool:
    """A stored draft longer than the box, written without knowing that: redrafted once (one
    that knew the limit and still ran over is left - the form is held instead)."""
    key = c.question.key
    return bool(
        c.max_chars
        and work.lengths.get(key, 0) > c.max_chars
        and work.limits.get(key) != c.max_chars
    )


class DraftService:
    def __init__(
        self,
        resumes: Mapping[str, RedactedResume],
        client: LLMClient | None = None,
        *,
        form_source: Callable[[], FormSource] | None = None,
        form_sources: Mapping[str, Callable[[], FormSource]] | None = None,
        session_factory: SessionFactory = session_scope,
        notes: RedactedResume | None = None,
        use_judge: bool = USE_JUDGE,
        max_consecutive_failures: int = 3,
        fetch_concurrency: int = 4,
    ) -> None:
        if notes is not None and not notes.safe:
            raise ValueError(f"the notes must not be sent: {', '.join(notes.problems)}")
        self._resumes = dict(resumes)
        self._use_judge = use_judge
        self._notes = notes.text if notes else ""
        self._version = version(notes)
        self._client = client
        # ATS slug -> how to open its form reader; `form_source` alone means Greenhouse
        self._form_sources = dict(form_sources or {})
        if form_source is not None:
            self._form_sources.setdefault("greenhouse", form_source)
        self._session_factory = session_factory
        self._max_failures = max_consecutive_failures
        self._concurrency = fetch_concurrency

    # --- 1. forms ------------------------------------------------------------------

    def fetch_forms(self, *, limit: int) -> FetchReport:
        """Read the form of up to `limit` new postings per ATS, in the queue's order."""
        if not self._form_sources:
            raise RuntimeError("DraftService.fetch_forms needs a form source")
        report = FetchReport()
        for ats, factory in self._form_sources.items():
            version = READER_VERSIONS.get(ats, "1")
            with self._session_factory() as session:
                repo = DraftRepository(session)
                # new postings, then forms an older reader read before it saw the whole page
                targets = [
                    *repo.without_form(ats, limit=limit),
                    *repo.stale_forms(ats, version, limit=limit),
                ]
            results = run_sync(self._fetch_all(factory, targets))
            for target, questions in zip(targets, results, strict=True):
                if questions is None:
                    report.failed += 1
                    continue
                classified = [classify(q) for q in questions]
                with self._session_factory() as session:
                    DraftRepository(session).store_form(
                        target.job_id,
                        ats=ats,
                        questions=[stored_question(c) for c in classified],
                        version=CLASSIFIER_VERSION,
                        reader_version=version,
                    )
                report.fetched += 1
                report.with_drafts += any(c.drafted_by_default for c in classified)
            log.info("drafting.forms", ats=ats, fetched=report.fetched, failed=report.failed)
        return report

    def reclassify(self) -> int:
        """Re-classify stored forms made by an older classifier (no network, no model). Their
        questions are the employer's text; only the kind and word limits change."""
        changed = 0
        with self._session_factory() as session:
            repo = DraftRepository(session)
            for job_id, stored in repo.forms_not_at(CLASSIFIER_VERSION):
                questions = [
                    classify(FormQuestion.model_validate(_question_fields(q))) for q in stored
                ]
                ats = repo.form_ats(job_id)
                repo.store_form(
                    job_id,
                    ats=ats,
                    questions=[stored_question(c) for c in questions],
                    version=CLASSIFIER_VERSION,
                )
                changed += 1
        log.info("drafting.reclassified", forms=changed)
        return changed

    async def _fetch_all(
        self, factory: Callable[[], FormSource], targets: Sequence[FormTarget]
    ) -> list[list[FormQuestion] | None]:
        source = factory()
        gate = asyncio.Semaphore(self._concurrency)

        async def one(target: FormTarget) -> list[FormQuestion] | None:
            async with gate:
                try:
                    return await source.fetch_form(target.board_token, target.source_job_id)
                except Exception as exc:  # a closed posting, a network error: try next run
                    log.info("drafting.form_failed", error=type(exc).__name__)
                    return None

        try:
            return list(await asyncio.gather(*(one(t) for t in targets)))
        finally:
            await source.aclose()

    # --- 2. drafts -----------------------------------------------------------------

    @property
    def version(self) -> str:
        return self._version

    def _jobs(self, retry_failed: bool, redraft: bool = False) -> tuple[list[_Job], int, int]:
        """(jobs to draft, waiting for the judge, resume not sendable)."""
        with self._session_factory() as session:
            works = DraftRepository(session).with_forms()
        jobs: list[_Job] = []
        waiting = not_sent = 0
        for work in works:
            questions = [FormQuestion.model_validate(q) for q in work.questions]
            wanted = [in_its_box(c, work.ats) for c in to_draft(questions)]
            todo = [
                c
                for c in wanted
                if c.question.key not in work.kept  # mine: edited or approved on the review page
                and (
                    c.question.key not in work.drafted
                    or (retry_failed and work.drafted[c.question.key] == AnswerStatus.FAILED.value)
                    or (redraft and work.versions.get(c.question.key) != self._version)
                    or _outgrows_its_box(c, work)
                )
            ]
            if not todo:
                continue
            if self._use_judge and work.judge_status not in _JUDGED:
                waiting += work.judge_status is None
                not_sent += work.judge_status == "not_sent"
                continue
            key = (work.judged_resume if self._use_judge else None) or work.resume_key
            resume = self._resumes.get(key)
            if resume is None or not resume.safe:
                not_sent += 1
                continue
            jobs.append(_Job(work, key, resume, todo))
        return jobs, waiting, not_sent

    @staticmethod
    def _posting(work: DraftWork) -> Posting:
        return Posting(work.company, work.title, relevant_excerpt(work.description).text)

    def plan(self, *, limit: int, retry_failed: bool = False, redraft: bool = False) -> DraftPlan:
        jobs, waiting, not_sent = self._jobs(retry_failed, redraft)
        plan = DraftPlan(waiting_for_judge=waiting, not_sent=not_sent)
        for job in jobs[:limit]:
            call = draft_request(
                self._posting(job.work), job.questions, job.resume.text, self._notes
            )
            plan.jobs += 1
            plan.questions += len(job.questions)
            # The check reads the same resume and posting plus the answers: about one more draft.
            plan.upper_bound_usd += 2 * estimate(call.request, batch=False)
        return plan

    def run(self, *, limit: int, retry_failed: bool = False, redraft: bool = False) -> DraftReport:
        if self._client is None:
            raise RuntimeError("DraftService.run needs an LLMClient")
        jobs, waiting, not_sent = self._jobs(retry_failed, redraft)
        report = DraftReport(waiting_for_judge=waiting, not_sent=not_sent)
        failures = 0
        for job in jobs[:limit]:
            try:
                rows = self._draft(job, report)
            except SpendCapReached as exc:
                report.stopped = str(exc)
                break
            self._store(job, rows, report)
            if all(row.status == AnswerStatus.FAILED.value for row in rows):
                failures += 1
            else:
                failures = 0
            if report.stopped:
                break
            if failures >= self._max_failures:
                report.stopped = f"{failures} drafts failed in a row"
                break
        log.info("drafting.done", **report.as_dict())
        return report

    def draft_one(self, job_id: uuid.UUID, question: FormQuestion, *, ats: str) -> DraftRow | None:
        """Draft one question of a posting whose form is not stored (Workday's is read from the
        page): the same resume, notes, fact-check and revision as any drafted answer, stored with
        the others. None when it cannot be drafted - no packet, the judge has not chosen a
        resume yet, the resume may not be sent, or it is not a question a model drafts."""
        if self._client is None:
            raise RuntimeError("DraftService.draft_one needs an LLMClient")
        with self._session_factory() as session:
            work = DraftRepository(session).work_for(job_id)
        if work is None or (self._use_judge and work.judge_status not in _JUDGED):
            return None
        key = (work.judged_resume if self._use_judge else None) or work.resume_key
        resume = self._resumes.get(key)
        if resume is None or not resume.safe:
            return None
        classified = in_its_box(classify(question), ats)
        if not classified.drafted_by_default:
            return None
        job = _Job(work, key, resume, [classified])
        report = DraftReport()
        try:
            rows = self._draft(job, report)
        except SpendCapReached as exc:
            log.warning("drafting.spend_cap", reason=str(exc)[:200])
            return None
        self._store(job, rows, report)
        return rows[0]

    def _call(self, request: Any, job: _Job, report: DraftReport) -> LLMResponse:
        assert self._client is not None
        response = self._client.complete(request, job_id=job.work.job_id)
        report.cost_usd += response.cost_usd
        report.cached += response.cached
        return response

    def _draft(self, job: _Job, report: DraftReport) -> list[DraftRow]:
        posting = self._posting(job.work)
        call = draft_request(posting, job.questions, job.resume.text, self._notes)
        ids = list(call.ids)
        try:
            drafts = parse_draft(self._ok(self._call(call.request, job, report)), ids)
        except (ProviderError, DraftAnswerError) as exc:
            error = {"error": f"drafting failed: {str(exc)[:300]}"}
            return [self._row(job, c, None, AnswerStatus.FAILED, error) for c in job.questions]
        base: dict[str, Any] = {"model": call.request.model}

        def grounded_all(
            texts: Mapping[str, str],
            claims: Mapping[str, list[Claim]],
            rejected: Mapping[str, str],
        ) -> dict[str, Grounded]:
            return {
                qid: ground(
                    texts[qid],
                    call.ids[qid],
                    claims.get(qid, []),
                    resume=job.resume.text,
                    posting=posting.excerpt,
                    notes=self._notes,
                    rejected=rejected.get(qid, ""),
                )
                for qid in texts
            }

        note: str | None = None
        try:
            claims, rejected = self._check(posting, call.ids, drafts, job, report)
        except (ProviderError, DraftAnswerError) as exc:
            claims, rejected, note = {}, {}, f"fact-check failed: {str(exc)[:300]}"
        except SpendCapReached as exc:
            claims, rejected, note = {}, {}, "not fact-checked: the spend cap was reached"
            report.stopped = str(exc)
        results = grounded_all(drafts, claims, rejected)
        first_round = {qid: list(g.unsupported) for qid, g in results.items()}

        flagged = {qid: g.revisable for qid, g in results.items() if g.revisable}
        revised: set[str] = set()
        if flagged and note is None:
            try:
                revision = revise_request(
                    posting,
                    {q: call.ids[q] for q in flagged},
                    drafts,
                    flagged,
                    job.resume.text,
                    self._notes,
                    others={
                        call.ids[q].question.label: text
                        for q, text in drafts.items()
                        if q not in flagged and text
                    },
                )
                texts = parse_draft(
                    self._ok(self._call(revision.request, job, report)), list(revision.ids)
                )
                new = {revision.ids[n]: text for n, text in texts.items()}
                questions = {q: call.ids[q] for q in new}
                rechecked, re_rejected = self._check(posting, questions, new, job, report)
                results |= grounded_all(new, rechecked, re_rejected)
                drafts |= new
                revised = set(new)
            except (ProviderError, DraftAnswerError) as exc:
                base["revision_error"] = str(exc)[:300]
            except SpendCapReached as exc:
                base["revision_error"] = "the spend cap was reached"
                report.stopped = str(exc)

        rows = []
        for qid, c in call.ids.items():
            grounded = results[qid]
            details = {
                **base,
                **grounded.as_dict(),
                "words": len(drafts[qid].split()),
                "revised": qid in revised,
                "first_round_unsupported": first_round[qid],
            }
            status = grounded.status
            if note:
                status = AnswerStatus.REVIEW
                details["problems"] = [*details["problems"], note]
            rows.append(self._row(job, c, drafts[qid], status, details))
        return rows

    @staticmethod
    def _ok(response: LLMResponse) -> str:
        if not response.ok:
            raise DraftAnswerError(response.error or response.outcome.value)
        return response.text

    def _check(
        self,
        posting: Posting,
        questions: Mapping[str, Classified],
        drafts: Mapping[str, str],
        job: _Job,
        report: DraftReport,
    ) -> tuple[dict[str, list[Claim]], dict[str, str]]:
        """(each answer's claims, why the checker would not send an answer - if it would not)."""
        request = check_request(posting, questions, drafts, job.resume.text, self._notes)
        text = self._ok(self._call(request, job, report))
        ids = list(questions)
        return parse_check(text, ids), parse_verdicts(text, ids)

    def _row(
        self,
        job: _Job,
        c: Classified,
        answer: str | None,
        status: AnswerStatus,
        details: dict[str, Any],
    ) -> DraftRow:
        return DraftRow(
            question_key=c.question.key,
            label=c.question.label,
            kind=c.kind.value,
            required=c.question.required,
            answer=answer,
            status=status.value,
            details={**details, "max_chars": c.max_chars} if c.max_chars else details,
            resume_key=job.resume_key,
            draft_version=self._version,
        )

    def _store(self, job: _Job, rows: Sequence[DraftRow], report: DraftReport) -> None:
        with self._session_factory() as session:
            DraftRepository(session).save(job.work.job_id, rows)
        statuses: dict[str, int] = {}
        for row in rows:
            statuses[row.status] = statuses.get(row.status, 0) + 1
            report.answers[row.status] = report.answers.get(row.status, 0) + 1
        report.jobs.append(JobSummary(job.work.job_id, job.work.title, job.work.company, statuses))

    def drafts(self, job_ids: Sequence[uuid.UUID] | None = None) -> list[dict[str, Any]]:
        """Stored drafts - for these jobs, or all - for a person to read (`--show`, `--read`)."""
        with self._session_factory() as session:
            return [
                {
                    "job_id": str(d.job_id),
                    "company": company,
                    "title": title,
                    "label": d.label,
                    "status": d.status,
                    "answer": d.answer,
                    "unsupported": d.details.get("unsupported", []),
                    "problems": d.details.get("problems", []),
                }
                for d, company, title in DraftRepository(session).drafts(job_ids)
            ]

    def counts(self) -> dict[str, int]:
        with self._session_factory() as session:
            return DraftRepository(session).counts()

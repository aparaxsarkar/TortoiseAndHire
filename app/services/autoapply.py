"""Pick jobs whose forms are fully answered and fill them in the browser (roadmap 3.3c).

`AutoApplyService.run` takes the plans of one ATS in the queue's order, leaves out jobs that
already have an attempt and - unless asked - plans with a question nothing can answer yet
(they wait for a draft or a standing answer; `make fill-report` lists them), then hands up to
`limit` of them to `ApplyService` as one batch. **Fill-and-stop** (ADR-0014 §5): the forms are
filled and read back, each tab is left open, and I read and press Submit; nothing here submits.

Logs carry ids and counts, never a value.
"""

from __future__ import annotations

import collections
import dataclasses
import re
import uuid
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from sqlalchemy.orm import Session

from app.applying import FieldAudit, PlanField
from app.cover.letter import Header, render_html
from app.db.repositories.apply_attempts import ApplyAttemptRepository
from app.db.repositories.drafts import DraftRepository
from app.db.session import session_scope
from app.fillers.mapper import COVER_SOURCE, is_cover_letter_box
from app.services.apply import ApplyJob, ApplyService, AttemptResult, SubmitRefused
from app.services.filling import FillService, JobPlan, follow_up, plan_fields

SessionFactory = Callable[[], AbstractContextManager[Session]]
# prints HTML to a one-page PDF at a path (the dedicated Chrome, headless: `app.browser.pdf`)
PdfPrinter = Callable[[str, Path], None]

LEVER = "lever"
GREENHOUSE = "greenhouse"
ASHBY = "ashby"
GREENHOUSE_HOSTS = ("job-boards.greenhouse.io", "boards.greenhouse.io")
ASHBY_HOSTS = ("jobs.ashbyhq.com",)


@dataclass
class Run:
    considered: int = 0
    already_attempted: int = 0
    incomplete: int = 0  # a question nothing can answer yet
    capped: int = 0  # auto-submit would pass today's caps: filled and left for me instead
    held_for_letter: int = 0  # carries a cover letter I have not checked enough of: left for me
    no_link: int = 0
    attempts: list[tuple[JobPlan, AttemptResult]] = field(default_factory=list)
    # what keeps forms from being complete: the employer's question text -> how many forms
    # (the first unanswered question of each), so a run that fills nothing can say why
    blockers: collections.Counter[str] = field(default_factory=collections.Counter)
    stuck: int = 0  # incomplete forms filled as far as they go, left open for me
    take_homes: int = 0  # forms whose only gap is an exercise / sample of mine: filled, left open


def _blocker(plan: JobPlan) -> str:
    """The employer's words for the first question that keeps this form incomplete."""
    try:
        question = plan.review[0][0]
        return str(question.label).strip()[:90] or "a question"
    except (IndexError, TypeError, AttributeError):
        return "a question"


def _apply_url(ats: str, payload: dict[str, object]) -> str | None:
    if ats == GREENHOUSE:
        # the application form is on the posting's own page - only where Greenhouse hosts it
        # (a company's own careers site may wrap it differently)
        page = str(payload.get("absolute_url") or "")
        return page if urlparse(page).hostname in GREENHOUSE_HOSTS else None
    if ats == ASHBY:
        # the form is the posting's own page with "/application" after it
        job_page = str(payload.get("jobUrl") or "")
        form = str(
            payload.get("applyUrl") or (f"{job_page.rstrip('/')}/application" if job_page else "")
        )
        return form if urlparse(form).hostname in ASHBY_HOSTS else None
    if ats == LEVER:
        link = payload.get("applyUrl") or (
            f"{payload['hostedUrl']}/apply" if payload.get("hostedUrl") else None
        )
        return str(link) if link else None
    return None


class AutoApplyService:
    def __init__(
        self,
        fill: FillService,
        apply: ApplyService,
        *,
        session_factory: SessionFactory = session_scope,
        pdf: PdfPrinter | None = None,
        letters_dir: Path | None = None,
        letter_forms_to_check: int = 0,
    ) -> None:
        self._fill = fill
        self._apply = apply
        self._session_factory = session_factory
        self._pdf = pdf
        self._letters_dir = letters_dir
        self._letters_to_check = letter_forms_to_check

    def run(
        self,
        *,
        ats: str = LEVER,
        limit: int = 3,
        include_incomplete: bool = False,
        job_id: uuid.UUID | None = None,
        redo: bool = False,
        submit: bool = False,
        with_cover_letter: bool = False,
    ) -> Run:
        """`with_cover_letter` takes only forms that have a cover letter box (optional ones too),
        so every form I read carries a letter. `redo` fills a job again although it already has
        an attempt (a new attempt row; the old one stays as history) - for one job picked with
        `job_id`, never for a sweep.
        `submit` presses Submit on a form that filled clean, but only for an ATS that has earned
        it (20 clean runs) and within today's caps - otherwise it raises `SubmitRefused`."""
        if redo and job_id is None:
            raise ValueError("redo needs a job_id")
        if submit and (why := self._apply.earned(ats)):
            raise SubmitRefused(why)
        plans = self._fill.plans(ats=ats)
        if job_id is not None:
            plans = [p for p in plans if p.job_id == job_id]
        if with_cover_letter:
            plans = [p for p in plans if any(is_cover_letter_box(q, p.ats) for q in p.questions)]
        return self._run(
            plans, limit=limit, include_incomplete=include_incomplete, redo=redo, submit=submit
        )

    def run_ranked(
        self, *, atses: Sequence[str], limit: int, submit: bool = False, stuck: int = 0
    ) -> Run:
        """The `limit` best-ranked complete forms **across** these ATSs, one batch (3.7: a
        scheduled run's budget is spent on the best forms there are, whichever ATS they are on).
        `submit` is a wish: Submit is pressed only for jobs whose ATS has earned it and while
        today's cap allows - every other job is filled and left for me, never refused."""
        plans = [p for p in self._fill.plans() if p.ats in atses]
        return self._run(
            plans, limit=limit, include_incomplete=False, redo=False, submit=submit, stuck=stuck
        )

    def _run(
        self,
        plans: Sequence[JobPlan],
        *,
        limit: int,
        include_incomplete: bool,
        redo: bool,
        submit: bool,
        stuck: int = 0,
    ) -> Run:
        """`stuck`: when there are fewer complete forms than `limit`, also fill up to this many of
        the best incomplete ones as far as they go - left open as needing me, so a run that has
        nothing complete still shows where it is stuck (asked 2026-12-08)."""
        run = Run()
        with self._session_factory() as session:
            done = ApplyAttemptRepository(session).attempted_jobs()
            drafts = DraftRepository(session)
            checked = ApplyAttemptRepository(session).letter_forms_submitted_by_me()
            payloads = {
                ats: drafts.payloads([p.job_id for p in plans if p.ats == ats], ats)
                for ats in {p.ats for p in plans}
            }
        earned: dict[str, bool] = {}
        chosen: list[tuple[JobPlan, ApplyJob]] = []
        waiting: list[JobPlan] = []  # incomplete, best first: candidates for `stuck`
        for plan in plans:
            if len(chosen) >= limit:
                break
            run.considered += 1
            if plan.job_id in done and not redo:
                run.already_attempted += 1
                continue
            take_home = bool(getattr(plan, "only_take_homes", False))
            if plan.review and not include_incomplete and not take_home:
                run.incomplete += 1
                run.blockers[_blocker(plan)] += 1
                waiting.append(plan)
                continue
            run.take_homes += take_home
            ats = plan.ats
            url = _apply_url(ats, payloads[ats].get(plan.job_id, {}))
            if url is None:
                run.no_link += 1
                continue
            fields, unanswered = plan_fields(plan, self._fill.profile)
            fields, unanswered = self._with_letter_pdf(plan, fields, unanswered)
            if ats not in earned:
                earned[ats] = self._apply.earned(ats) is None
            press = submit and earned[ats] and not plan.review  # (a take-home blank: never sent)
            left = None  # why it is left to me, for the record
            if submit and not earned[ats]:
                left = f"filled: {ats} has not earned auto-submit yet"
            elif submit and plan.review:
                left = "filled: a take-home question is yours to do"
            if press and checked < self._letters_to_check and _carries_letter(plan, fields):
                # the first letter forms are mine to read before any is sent for me
                press, run.held_for_letter = False, run.held_for_letter + 1
                left = "filled: it carries a cover letter for you to read first"
            chosen_to_send = sum(j.submit for _, j in chosen)
            if press and (refused := self._apply.submit_refusal(ats, chosen=chosen_to_send)):
                press, run.capped = False, run.capped + 1  # filled, left for me to submit
                left = f"filled: {refused}"
            chosen.append(
                (
                    plan,
                    ApplyJob(
                        plan.job_id,
                        ats,
                        url,
                        fields,
                        plan.resume_key,
                        unanswered,
                        press,
                        # (a question stored without its words - Lever's surveys keep only
                        # the field's name - is read from the page instead, with its words)
                        frozenset(q.key for q in plan.questions if q.label.strip() != q.key),
                        # (Ashby reveals questions after answers; Lever shows a country's
                        # survey once the country is picked)
                        follow_up(plan, self._fill.profile) if ats in ("ashby", LEVER) else None,
                        left,
                    ),  # fmt: skip
                )
            )
        for plan in waiting[: max(0, min(stuck, limit - len(chosen)))]:
            url = _apply_url(plan.ats, payloads[plan.ats].get(plan.job_id, {}))
            if url is None:
                continue
            fields, unanswered = plan_fields(plan, self._fill.profile)
            fields, unanswered = self._with_letter_pdf(plan, fields, unanswered)
            chosen.append(
                (
                    plan,
                    ApplyJob(
                        plan.job_id, plan.ats, url, fields, plan.resume_key, unanswered, False,
                        frozenset(q.key for q in plan.questions if q.label.strip() != q.key),
                        follow_up(plan, self._fill.profile)
                        if plan.ats in ("ashby", LEVER)
                        else None,
                    ),
                )
            )  # fmt: skip
            run.stuck += 1
        if chosen:
            results = self._apply.run_batch([job for _, job in chosen])
            run.attempts = [(plan, res) for (plan, _), res in zip(chosen, results, strict=True)]
        return run

    def _with_letter_pdf(
        self, plan: JobPlan, fields: list[PlanField], unanswered: tuple[FieldAudit, ...]
    ) -> tuple[list[PlanField], tuple[FieldAudit, ...]]:
        """A cover letter *file* box gets the letter printed to a one-page PDF (a text box
        already has its text). If the PDF can't be made the box is left unanswered, with the
        reason: the form is filled and left for me, never sent without it."""
        out: list[PlanField] = []
        lost: list[FieldAudit] = []
        pdf: Path | None = None
        for f in fields:
            if f.source != COVER_SOURCE or f.kind != "file":
                out.append(f)
                continue
            try:
                if pdf is None:
                    pdf = self._print_letter(plan)
                out.append(dataclasses.replace(f, value=str(pdf)))
            except Exception as exc:  # the browser, the disk, a letter that overflowed a page
                lost.append(
                    FieldAudit(
                        f.key,
                        f.label,
                        "file",
                        "-",
                        written=False,
                        verified=False,
                        problem=f"the cover letter PDF could not be made ({type(exc).__name__})",
                    )
                )
        return out, (*unanswered, *lost)

    def _print_letter(self, plan: JobPlan) -> Path:
        if plan.cover is None or self._pdf is None or self._letters_dir is None:
            raise RuntimeError("no way to print the letter")
        header, letter = plan.cover
        dest = self._letters_dir / str(plan.job_id) / letter_file_name(header)
        self._pdf(render_html(header, letter), dest)
        pages = pdf_pages(dest)
        if pages != 1:
            dest.unlink(missing_ok=True)
            raise ValueError(f"the letter printed on {pages} pages")
        return dest


def letter_file_name(header: Header) -> str:
    """What the employer sees as the file's name: "<Name> Cover Letter.pdf"."""
    name = re.sub(r"[^\w .-]", "", header.name).strip() or "Applicant"
    return f"{name} Cover Letter.pdf"


def pdf_pages(path: Path) -> int:
    from pypdf import PdfReader

    return len(PdfReader(path).pages)


def _carries_letter(plan: JobPlan, fields: Sequence[PlanField]) -> bool:
    return plan.cover is not None and any(f.source == COVER_SOURCE for f in fields)

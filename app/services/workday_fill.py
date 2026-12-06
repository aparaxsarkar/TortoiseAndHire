"""Filling a Workday application wizard, step by step (roadmap 3.8c; fill-and-stop).

After the account (3.8b) the tab is on the wizard. For each step it knows, every question the
page shows is decided by the same mapper as the other sites (`app.fillers.decide`, ats
`workday`), written, read back and checked. A question nothing can answer, a value that didn't
hold, or a complaint from the page stops the job at that step: the tab stays open, the attempt
is `needs_review` with the reason. Only when a step is clean does it press "Save and Continue".
The last step it presses is Review's predecessor: **it never presses Submit**. Audits carry
names and sources, never values.
"""

from __future__ import annotations

import datetime as dt
import time
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.applying import FieldAudit, FieldKind, WorkdayWizard
from app.applying.types import PlanField, verify
from app.applying.workday import WdField
from app.db.repositories.apply_attempts import ApplyAttemptRepository
from app.db.session import session_scope
from app.drafting.questions import classify
from app.fillers import FillContext, Outcome, decide, question_from_stored
from app.models import ApplicationPacket, Company, Job
from app.models.enums import AttemptStatus
from app.profile import LoadedProfile
from app.resume_choice.policy import USE_JUDGE
from app.schemas.forms import FormQuestion

log = structlog.get_logger(__name__)

SessionFactory = Callable[[], AbstractContextManager[Session]]

PAGE_WAIT = 25.0  # seconds for a step's questions to be drawn (the frame comes first)
MAX_STEPS = 10  # a wizard has six or seven; more is something this code does not understand
# the steps with a filler so far
KNOWN_STEPS = frozenset(
    {
        "my information",
        "my experience",
        "application questions",
        "voluntary disclosures",
        "self identify",
    }
)

_FIELD_TYPES = {
    "text": ("input_text",),
    "textarea": ("textarea",),
    "radio": ("multi_value_single_select",),
    "dropdown": ("multi_value_single_select",),
    "search": ("multi_value_single_select",),
    "checkbox": ("multi_value_single_select",),
    "checks": ("multi_value_multi_select",),
    "date": ("input_text",),
}


@dataclass(frozen=True)
class StepResult:
    name: str
    audits: tuple[FieldAudit, ...] = ()
    problems: tuple[str, ...] = ()  # why the step can't go on: kinds and labels, no values
    moved: bool = False


@dataclass
class WorkdayRun:
    audits: list[FieldAudit] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)  # the steps filled, in order
    stopped: str | None = None  # why it stopped, if it did
    status: AttemptStatus = AttemptStatus.NEEDS_REVIEW


def _kind(item: WdField) -> FieldKind:
    if item.control in ("radio", "dropdown", "search"):
        return "pick"
    if item.control == "checkbox":
        return "checkbox"
    if item.control == "checks":
        return "picks"
    if item.control == "date":
        return "date"
    if item.control == "file":
        return "file"
    return "textarea" if item.control == "textarea" else "text"


def _question(item: WdField, options: tuple[str, ...]):  # type: ignore[no-untyped-def]
    if item.control == "checkbox":  # a lone tick: its own words are the one thing to agree to
        options = (item.label,)
    stored = {
        "key": item.key,
        "label": item.label,
        "required": item.required,
        "field_types": list(_FIELD_TYPES.get(item.control, ("input_text",))),
        "options": list(options),
    }
    kind = classify(FormQuestion.model_validate(stored)).kind.value
    return question_from_stored({**stored, "kind": kind})


def _drawn(wizard: WorkdayWizard, sleep: Callable[[float], None], wait: float) -> list[WdField]:
    """The step's questions once the page has finished drawing them: some are there, and the
    same ones are there a second later (the frame comes first, the form fills in after)."""
    waited = 0.0
    last: list[str] | None = None
    while True:
        items = wizard.fields()
        keys = [f.key for f in items]
        if items and keys == last:
            return items
        if waited >= wait:
            return items
        last = keys
        sleep(1.0)
        waited += 1.0


def fill_step(
    wizard: WorkdayWizard,
    ctx: FillContext,
    *,
    sleep: Callable[[float], None] = time.sleep,
    wait: float = PAGE_WAIT,
) -> StepResult:
    """Fill every question of the current step and say whether it can go on."""
    items = _drawn(wizard, sleep, wait)
    name = wizard.step()
    if not items:
        return StepResult(name, (), (f"nothing drawn on the step: {name or 'unknown'}",))
    audits: list[FieldAudit] = []
    problems: list[str] = []
    for item in items:
        if item.control == "other":
            if item.required:
                problems.append(f"a control I can't write: {item.label[:60]}")
            continue
        options = item.options
        # (a search list may be a tree - "Job Sites" > "LinkedIn" - so what it shows first is not
        # the answers; the answer is decided without it and found by the page code)
        if item.control == "dropdown":
            try:
                options = wizard.options(item)
            except Exception:  # a list that wouldn't open: the answer is judged without it
                options = ()
        q = _question(item, options)
        d = decide(q, ctx)
        kind = _kind(item)
        if d.outcome is Outcome.REVIEW:
            problems.append(f"needs an answer: {item.label[:60]}")
            audits.append(
                FieldAudit(
                    item.key,
                    item.label[:90],
                    kind,
                    "-",
                    False,
                    False,
                    problem=d.reason,
                )
            )
            continue
        if d.outcome is Outcome.BLANK:
            if item.required and not item.value:
                problems.append(f"required and nothing to put: {item.label[:60]}")
            continue
        value = "true" if item.control == "checkbox" else d.value  # (a fill of a tick is a tick)
        plan = PlanField(item.key, item.label[:90], item.element, kind, d.source, value)
        if item.value and verify(plan, wizard.read(item)):  # already what I would write
            audits.append(FieldAudit(item.key, plan.label, plan.kind, d.source, False, True))
            continue
        try:
            try:
                wizard.write(item, value)
            except Exception:  # a list that was still closing from the last answer: once more
                sleep(1.0)
                wizard.write(item, value)
            got = wizard.read(item)
        except Exception as exc:
            audits.append(
                FieldAudit(
                    item.key,
                    plan.label,
                    plan.kind,
                    d.source,
                    False,
                    False,
                    problem=type(exc).__name__,
                )
            )
            problems.append(f"could not write: {item.label[:60]}")
            continue
        ok = verify(plan, got)
        audits.append(
            FieldAudit(
                item.key,
                plan.label,
                plan.kind,
                d.source,
                True,
                ok,
                length=len(d.value) if kind == "text" else None,
                problem=None if ok else "read back differs",
            )
        )
        if not ok:
            problems.append(f"did not hold: {item.label[:60]}")
    return StepResult(name, tuple(audits), tuple(problems))


class WorkdayFillService:
    def __init__(
        self,
        loaded: LoadedProfile,
        *,
        session_factory: SessionFactory = session_scope,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._loaded = loaded
        self._session_factory = session_factory
        self._sleep = sleep

    def context(self, job_id: uuid.UUID) -> FillContext:
        with self._session_factory() as session:
            row = session.execute(
                select(Job.title, Company.name, Job.location_raw, Job.employment_type)
                .join(Company, Company.id == Job.company_id)
                .where(Job.id == job_id)
            ).one()
        title, company, location, employment = row
        with self._session_factory() as session:
            packet = session.execute(
                select(ApplicationPacket.resume_key, ApplicationPacket.judged_resume).where(
                    ApplicationPacket.job_id == job_id
                )
            ).first()
        key = ((packet[1] if USE_JUDGE else None) or packet[0]) if packet else "sde"
        resume = str(self._loaded.resume_path(key))
        return FillContext(
            self._loaded.profile, company, title, resume, {}, "workday", location or "",
            employment or "",
        )  # fmt: skip

    def run(self, wizard: WorkdayWizard, ctx: FillContext) -> WorkdayRun:
        """Fill the steps from where the tab is, stopping at the first thing not clean."""
        out = WorkdayRun()
        for _ in range(MAX_STEPS):
            _drawn(wizard, self._sleep, PAGE_WAIT)
            name = wizard.step()
            if name.lower() == "review":  # every step is filled: the rest (Submit) is mine
                out.steps.append(name)
                out.status = (
                    AttemptStatus.FILLED
                    if all(a.verified for a in out.audits)
                    else (AttemptStatus.NEEDS_REVIEW)
                )
                return out
            if name.lower() not in KNOWN_STEPS:
                out.stopped = f"step not built yet: {name or 'unknown'}"
                return out
            result = fill_step(wizard, ctx, sleep=self._sleep)
            out.audits.extend(result.audits)
            out.steps.append(result.name)
            if result.problems:
                out.stopped = f"{result.name}: " + "; ".join(result.problems[:4])
                return out
            if not wizard.next():
                out.stopped = f"{result.name}: the page did not move on: " + "; ".join(
                    wizard.errors()[:3]
                )
                return out
        out.stopped = "too many steps"
        return out

    def record(self, job_id: uuid.UUID, url: str, out: WorkdayRun) -> uuid.UUID:
        """The attempt as a row: fields as audits (no values), status by what stopped it."""
        with self._session_factory() as session:
            repo = ApplyAttemptRepository(session)
            attempt = repo.create(job_id, ats="workday", url=url, resume_key=None)
            repo.save(
                attempt.id,
                status=out.status,
                fields=[a.as_dict() for a in out.audits],
                screenshots=[],
                error=out.stopped,
                finished_at=dt.datetime.now(dt.UTC),
            )
            return attempt.id

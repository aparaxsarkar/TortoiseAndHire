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
import re
import time
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field, replace

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.applying import FieldAudit, FieldKind, WorkdayWizard
from app.applying.dates import date_parts, same_date
from app.applying.types import PlanField, verify
from app.applying.workday import (
    WdField,
    source_rank,
)
from app.db.repositories.apply_attempts import ApplyAttemptRepository
from app.db.session import session_scope
from app.drafting.questions import DRAFTED, classify
from app.fillers import (
    SCHOOL,
    WEBSITE,
    WORK,
    Decision,
    FillContext,
    Outcome,
    decide,
    entry_answer,
    question_from_stored,
    wanted,
)
from app.fillers.options import choose, choose_containing, choose_degree
from app.models import ApplicationPacket, Company, Job
from app.models.enums import AttemptStatus
from app.profile import LoadedProfile
from app.profile.model import Profile
from app.resume_choice.policy import USE_JUDGE
from app.schemas.forms import FormQuestion
from app.services.workday_drafting import Drafter

log = structlog.get_logger(__name__)

SessionFactory = Callable[[], AbstractContextManager[Session]]

PAGE_WAIT = 25.0  # seconds for a step's questions to be drawn (the frame comes first)
FOLLOW_PASSES = (
    2  # times a step that will not move on is read again for questions an answer revealed
)
FOLLOW_WAIT = 3.0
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
    "file": ("input_file",),
}


@dataclass(frozen=True)
class StepResult:
    name: str
    audits: tuple[FieldAudit, ...] = ()
    problems: tuple[str, ...] = ()  # why the step can't go on: kinds and labels, no values
    essays: tuple[str, ...] = ()  # the keys of free-text questions left open, to be drafted
    moved: bool = False


@dataclass
class WorkdayRun:
    audits: list[FieldAudit] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)  # the steps filled, in order
    stopped: str | None = None  # why it stopped, if it did
    status: AttemptStatus = AttemptStatus.NEEDS_REVIEW

    @property
    def drafted(self) -> bool:
        """Did a free-text answer written by the AI go into this form? (Such a form is left for
        me to read before it is sent - said 2026-12-29, until I say it works well.)"""
        return any(a.source == "drafted" for a in self.audits)


_MORE_DETAILS = re.compile(
    r"please (provide|give)( us( with)?)? (further|more|additional) (details|information)\.?", re.I
)


def _holds(item: WdField, plan: PlanField, got: str, options: tuple[str, ...] = ()) -> bool:
    """Is what the page now shows what I meant to write? (A date may show a day I left out.) A
    list's other option that starts with my words is not mine: "I am not a Veteran, but am a
    Military Spouse" begins "I am not a Veteran" and was taken for it, kept from an earlier try."""
    if item.control == "date":
        return same_date(plan.value, got)
    if plan.kind == "pick" and options:
        shown = " ".join(got.split()).lower()
        mine = {" ".join(w.split()).lower() for w in (plan.value, *plan.alternatives)}
        if shown not in mine and any(" ".join(o.split()).lower() == shown for o in options):
            return False
    return verify(plan, got)


def _base(name: str) -> str:
    """A step's name without a part count ("Application Questions 1 of 2"), lower case."""
    return re.sub(r"\s+\d+\s+of\s+\d+$", "", name.strip(), flags=re.I).lower()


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


def _page_date(value: str) -> str:
    """A date as the page shows it: "2027-05-24" is "05/24/2027", "2027-05" is "05/2027". A date
    already written with slashes is left as it is."""
    parts = date_parts(value)
    if parts is None or parts[1] is None:  # (nothing, or a bare year: as it is)
        return value
    year, month, day = parts
    return f"{month:02d}/{day:02d}/{year}" if day else f"{month:02d}/{year}"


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


MAX_ENTRY_FIELDS = 60  # a step's panels hold a dozen fields each: more is not understood
ENTRY_SETTLE = 1.0  # seconds after a write for the page to redraw (a tick hides "To")


def _entry_label(section: str, n: int, item: WdField) -> str:
    word = {WORK: "job", SCHOOL: "school", WEBSITE: "website"}.get(section, section)
    return f"{word} {n + 1}: {item.label[:60]}"


def _write_entry_field(
    wizard: WorkdayWizard,
    item: WdField,
    candidates: tuple[str, ...],
    sleep: Callable[[float], None],
) -> str | None:
    """Write the first wording the control accepts; the value that holds, or None."""
    if item.control in ("text", "textarea", "date", "checkbox"):
        wizard.write(item, candidates[0])
        return candidates[0]
    if item.control == "dropdown":
        options = wizard.options(item)
        if item.key == "degree":  # (never the first of two "Masters": Technology is not Science)
            hit = choose_degree(options, candidates)
        else:
            hit = choose(options, candidates) or choose_containing(options, candidates)
        if hit is None:
            return None
        wizard.write(item, hit)
        return hit
    if item.control == "search":
        # (a search list shows nothing until a name is typed: each wording is searched for in turn
        # by the page code, which takes the one that equals it; none that equals one is a miss)
        for wording in candidates:
            try:
                wizard.write(item, wording)
            except LookupError:
                continue
            return wording
        return None
    raise LookupError("a control I don't write")


CLEAR_PASSES = 5  # times a "duplicate" complaint is answered before the step counts as refused


def _retype_websites(wizard: WorkdayWizard, profile: Profile) -> int:
    """Write each website panel's link again, one at a time: the page sometimes calls two links
    duplicates that are not (it had not taken the second one in when Save was pressed). How many
    panels were written."""
    written = 0
    panels: list[str] = []
    for item in wizard.fields():
        if not item.group.startswith(WEBSITE + "-") or item.key != "url":
            continue
        if item.group not in panels:
            panels.append(item.group)
        answer = entry_answer(WEBSITE, panels.index(item.group), "url", profile)
        if answer is not None:
            wizard.write(item, answer.candidates[0])
            written += 1
    return written


def _press_past_duplicates(wizard: WorkdayWizard, out: WorkdayRun, profile: Profile) -> bool:
    """Press Save and Continue, taking away what the page calls a duplicate until it moves on.
    A website panel that had to go is put on the record: its fields were written and verified,
    and the form no longer holds them. A form left with no website at all is not `filled`."""
    moved = wizard.next()
    said = "duplicate website" in " ".join(wizard.errors()).lower()
    if not moved and said and _retype_websites(wizard, profile):  # (before a panel is taken away)
        log.info("workday.websites_retyped")
        moved = wizard.next()
    before = after = 0
    for attempt in range(CLEAR_PASSES):
        if moved:
            break
        if attempt == 0:
            before = after = wizard.entry_count(WEBSITE)
        if not wizard.clear_duplicates(wizard.errors()):
            break
        after = wizard.entry_count(WEBSITE)
        moved = wizard.next()
    if after < before:
        gone = before - after
        log.warning("workday.website_panels_removed", removed=gone, left=after)
        problem = f"{gone} website panel(s) removed: the page called them duplicates"
        out.audits.append(
            FieldAudit(
                "webAddress.removed", "Websites", "text", "-", False, after > 0, problem=problem
            )
        )
    return moved


ENTRY_SETTLE_POLLS = 6  # looks (half a second apart) before trusting a count of panels


def _settled_count(wizard: WorkdayWizard, section: str, sleep: Callable[[float], None]) -> int:
    """How many panels the section has once the page has finished drawing the ones it saved: a
    form that is gone back to draws its saved jobs and schools a moment after its fields, and a
    count taken too early makes a second copy of a panel that is still on its way (Workday then
    keeps one of the two: a school went missing from a form, 2026-12-15)."""
    seen = wizard.entry_count(section)
    steady = 0
    for _ in range(ENTRY_SETTLE_POLLS):
        sleep(0.5)
        now = wizard.entry_count(section)
        steady = steady + 1 if now == seen else 0
        seen = now
        if steady >= 2:
            break
    return seen


def fill_entries(
    wizard: WorkdayWizard,
    profile: Profile,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[list[FieldAudit], list[str]]:
    """My Experience's work history and schools: a panel per job (all of them) and per school
    (the two most recent), each field from the profile. Panels are made with the section's Add
    until there are enough; a panel already there (an earlier run, or Workday's own reading of
    the resume) is written over, not added to. The page is read again after every write, because
    a tick on "I currently work here" takes the end date away."""
    audits: list[FieldAudit] = []
    problems: list[str] = []
    for section in (WORK, SCHOOL, WEBSITE):
        if not wizard.has_section(section):
            continue  # (an employer that asks for the resume only)
        have = _settled_count(wizard, section, sleep)
        while have < wanted(section, profile):
            now = wizard.add_entry(section)
            if now <= have:
                problems.append(f"could not add another {section} entry")
                break
            have = now
    done: set[tuple[str, str]] = set()
    missed: list[tuple[WdField, tuple[str, ...]]] = []  # search lists with no wording found
    for _ in range(MAX_ENTRY_FIELDS):
        items = [f for f in wizard.fields() if f.group]
        todo = next((f for f in items if (f.group, f.key) not in done), None)
        if todo is None:
            break
        done.add((todo.group, todo.key))
        section = todo.group.rsplit("-", 1)[0]
        panels = list(dict.fromkeys(f.group for f in items if f.group.startswith(section + "-")))
        n = panels.index(todo.group)
        if n >= wanted(section, profile):
            continue  # a panel beyond the ones I want: left alone
        label = _entry_label(section, n, todo)
        name = f"{section}[{n}].{todo.key}"
        answer = entry_answer(section, n, todo.key, profile)
        if answer is None:
            if todo.required and not todo.value:
                problems.append(f"required and nothing to put: {label}")
            continue
        if todo.control == "other":
            if todo.required:
                problems.append(f"a control I can't write: {label}")
            continue
        kind = _kind(todo)
        held = PlanField(
            name, label, todo.element, kind, answer.source, answer.candidates[0],
            alternatives=answer.candidates[1:] if kind == "pick" else (),
        )  # fmt: skip
        # (a degree is always written again: "Masters of Technology" starts with "Masters", so the
        # loose read-back would take it for "Master of Science")
        if todo.value and todo.key != "degree" and verify(held, todo.value):  # already mine
            audits.append(FieldAudit(name, label, kind, answer.source, False, True))
            continue
        try:
            value = _write_entry_field(wizard, todo, answer.candidates, sleep)
        except Exception as exc:
            audits.append(
                FieldAudit(
                    name, label, kind, answer.source, False, False, problem=type(exc).__name__
                )
            )
            problems.append(f"could not write: {label}")
            if todo.control == "search":
                missed.append((todo, answer.candidates))
            continue
        if value is None:
            if todo.control == "search":
                missed.append((todo, answer.candidates))
            # an optional box with nothing to match (a field of study the list lacks) is left
            # empty and said so; a required one stops the step
            ok = not todo.required
            audits.append(
                FieldAudit(name, label, kind, answer.source, False, ok, problem="no such option")
            )
            if todo.required:
                problems.append(f"no such option: {label}")
            continue
        sleep(ENTRY_SETTLE)
        plan = PlanField(name, label, todo.element, kind, answer.source, value)
        ok = verify(plan, wizard.read(todo))
        audits.append(
            FieldAudit(
                name,
                label,
                kind,
                answer.source,
                True,
                ok,
                length=len(value) if kind in ("text", "textarea") else None,
                problem=None if ok else "read back differs",
            )
        )
        if not ok:
            problems.append(f"did not hold: {label}")
    _clear_strays(wizard, missed, sleep)
    return audits, problems


STRAY_LOOKS = 4  # looks, a second apart, for a row the page chose late


def _clear_strays(
    wizard: WorkdayWizard,
    missed: list[tuple[WdField, tuple[str, ...]]],
    sleep: Callable[[float], None],
) -> None:
    """A search list that had none of my wordings is meant to stay empty; the page sometimes
    chooses a row of its own a few seconds after Enter (a field of study held "Archaeology"). Look
    again once the page has settled and take back anything that is not one of my wordings."""
    for _ in range(STRAY_LOOKS if missed else 0):
        sleep(ENTRY_SETTLE)
        now = {(f.group, f.key): f for f in wizard.fields() if f.group}
        for item, wordings in missed:
            found = now.get((item.group, item.key))
            if found is None or not found.value.strip():
                continue
            held = PlanField(item.key, item.label, found.element, "pick", "-", wordings[0])
            if any(verify(replace(held, value=w), found.value) for w in wordings):
                continue
            wizard.clear(found)
            log.warning("workday.stray_choice_cleared", field=item.key)


SKILL_GROUPS = ("languages", "ml_ai", "backend", "data", "infra", "frontend")
SKILLS_ADDED = 10  # how many of my skills go into a skills box


def _fill_skills(
    wizard: WorkdayWizard, item: WdField, profile: Profile
) -> tuple[FieldAudit, list[str]]:
    """The skills box: my skills from the profile, languages first, each picked from the list's
    own entries. Only the skills the list has are added; nothing is guessed."""
    names: dict[str, None] = {}
    for group in SKILL_GROUPS:
        for skill in profile.skills.get(group, []):
            names.setdefault(skill, None)
    label = item.label[:90]
    if not names:
        return (
            FieldAudit(
                item.key, label, "picks", "-", False, not item.required, problem="no skills"
            ),
            [f"needs an answer: {label[:60]}"] if item.required else [],
        )
    try:
        added = wizard.add_skills(item, list(names), SKILLS_ADDED)
    except Exception as exc:
        return (
            FieldAudit(item.key, label, "picks", "profile:skills", False, False,
                       problem=type(exc).__name__),
            [f"could not write: {label[:60]}"],
        )  # fmt: skip
    ok = bool(added) or not item.required
    audit = FieldAudit(
        item.key, label, "picks", "profile:skills", bool(added), ok, length=len(added),
        problem=None if added else "no skill found in the list",
    )  # fmt: skip
    return audit, ([] if ok else [f"needs an answer: {label[:60]}"])


def fill_step(
    wizard: WorkdayWizard,
    ctx: FillContext,
    *,
    sleep: Callable[[float], None] = time.sleep,
    wait: float = PAGE_WAIT,
    draft: Callable[[WdField], str | None] | None = None,
) -> StepResult:
    """Fill every question of the current step and say whether it can go on. `draft` writes an
    answer for a free-text question nothing else answers (off unless the caller gives one)."""
    items = _drawn(wizard, sleep, wait)
    name = wizard.step()
    if not items:
        return StepResult(name, (), (f"nothing drawn on the step: {name or 'unknown'}",))
    audits: list[FieldAudit] = []
    problems: list[str] = []
    essays: list[str] = []
    if name.lower() == "my experience":
        made, trouble = fill_entries(wizard, ctx.profile, sleep=sleep)
        audits += made
        problems += trouble
        items = _drawn(wizard, sleep, wait)  # (panels were added: the step has more questions)
    asked = ""  # the question before this one: "further details" are about it
    for item in items:
        if item.group:  # an entry's field: written above
            continue
        before, asked = asked, item.label
        if item.control == "other":
            if item.required:
                problems.append(f"a control I can't write: {item.label[:60]}")
            # (said on the record either way: an optional box left empty was once passed over in
            # silence - CMU's LinkedIn and Websites - and nobody knew it was there)
            audits.append(
                FieldAudit(item.key, item.label[:90], "text", "-", False, not item.required,
                           problem="a control I don't write")
            )  # fmt: skip
            continue
        if item.key == "skills" and item.control == "search":
            audit, trouble = _fill_skills(wizard, item, ctx.profile)
            audits.append(audit)
            problems += trouble
            continue
        options = item.options
        # (a search list may be a tree - "Job Sites" > "LinkedIn" - so what it shows first is not
        # the answers; the answer is decided without it and found by the page code)
        if item.control == "dropdown":
            try:
                options = wizard.options(item)
            except Exception:  # a list that wouldn't open: the answer is judged without it
                options = ()
        if item.control == "textarea" and _MORE_DETAILS.fullmatch(item.label.strip(" *")):
            if "sponsor" in before.lower():  # (else it is "details" about I don't know what)
                q = _question(replace(item, label=f"{before} {item.label}"), options)
            else:
                q = _question(item, options)
        else:
            q = _question(item, options)
        d = decide(q, ctx)
        kind = _kind(item)
        if d.outcome is Outcome.REVIEW and draft is not None and q.kind in DRAFTED:
            text = draft(item)  # (a question about me or the role: written from my resume)
            if text:
                d = Decision(q.key, Outcome.FILL, "drafted", (text,))
        if d.outcome is Outcome.REVIEW:
            if q.kind in DRAFTED:
                essays.append(item.key)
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
        if item.control == "date":
            value = _page_date(value)  # (the profile keeps "2027-05-24"; the page reads 05/24/2027)
        plan = PlanField(
            item.key,
            item.label[:90],
            item.element,
            kind,
            d.source,
            d.values[0] if kind == "pick" and d.values else value,
            alternatives=d.values[1:] if kind == "pick" else (),
        )
        # (a step read again must leave the last resort it chose: "Company Website" is none of
        # the wordings, and writing over it lost it, 2026-12-16)
        kept = item.key == "source" and source_rank(item.value.split("\n")[0]) is not None
        if item.value and (kept or _holds(item, plan, wizard.read(item), options)):  # already mine
            audits.append(FieldAudit(item.key, plan.label, plan.kind, d.source, False, True))
            continue
        chosen: str | None = None
        try:
            try:
                chosen = wizard.write(item, value)
            except Exception as first:
                try:
                    if isinstance(first, LookupError):
                        raise first  # (the list has no such option: the same write finds none)
                    sleep(1.0)  # a list that was still closing from the last answer: once more
                    chosen = wizard.write(item, value)
                except LookupError:
                    # a search list that has no such option: decide again knowing what it has
                    # (the answer for "how did you hear" falls back to another honest source)
                    if item.control != "search":
                        raise
                    again = decide(_question(item, wizard.search_options(item)), ctx)
                    if again.outcome is not Outcome.FILL or again.value == value:
                        raise
                    value = again.value
                    plan = PlanField(item.key, plan.label, item.element, kind, again.source, value)
                    d = again
                    chosen = wizard.write(item, value)
            if chosen is not None:  # (the page had none of my wordings and took another place)
                plan = PlanField(
                    item.key, plan.label, item.element, kind, "constant:how_heard-any", chosen
                )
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
        ok = _holds(item, plan, got, options)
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
    return StepResult(name, tuple(audits), tuple(problems), tuple(essays))


def only_essays_left(result: StepResult) -> bool:
    """Are free-text questions the only thing keeping the step from going on? Then (and only
    then) drafting them is worth paying for: a form with anything else open stops anyway."""
    return bool(result.essays) and len(result.problems) == len(result.essays)


class WorkdayFillService:
    def __init__(
        self,
        loaded: LoadedProfile,
        *,
        session_factory: SessionFactory = session_scope,
        sleep: Callable[[float], None] = time.sleep,
        drafter: Drafter | None = None,
    ) -> None:
        self._loaded = loaded
        self._session_factory = session_factory
        self._sleep = sleep
        self._drafter = drafter  # None: a free-text question stops the form for me

    def _draft_for(self, ctx: FillContext) -> Callable[[WdField], str | None] | None:
        drafter, job_id = self._drafter, ctx.job_id
        if drafter is None or job_id is None:
            return None

        def draft(item: WdField) -> str | None:
            question = FormQuestion.model_validate(
                {
                    "key": item.key,
                    "label": item.label,
                    "required": item.required,
                    "field_types": list(_FIELD_TYPES.get(item.control, ("input_text",))),
                    "options": [],
                }
            )
            try:
                return drafter(job_id, question)
            except Exception as exc:  # (a failed call leaves the question for me, as before)
                log.warning("workday.draft_failed", error=type(exc).__name__)
                return None

        return draft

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
            employment or "", job_id=job_id,
            transcript_path=str(self._loaded.document_path("transcript") or ""),
        )  # fmt: skip

    def _step(
        self,
        wizard: WorkdayWizard,
        ctx: FillContext,
        draft: Callable[[WdField], str | None] | None,
        wait: float = PAGE_WAIT,
    ) -> StepResult:
        """The step filled without any drafting first; the free-text questions are drafted (a
        second pass that finds the rest already answered) only when they are all that is left -
        said 2026-12-20: no tokens on a form that something else would stop anyway."""
        result = fill_step(wizard, ctx, sleep=self._sleep, wait=wait)
        if draft is not None and only_essays_left(result):
            return fill_step(wizard, ctx, sleep=self._sleep, wait=FOLLOW_WAIT, draft=draft)
        return result

    def run(self, wizard: WorkdayWizard, ctx: FillContext) -> WorkdayRun:
        """Fill the steps from where the tab is, stopping at the first thing not clean."""
        out = WorkdayRun()
        draft = self._draft_for(ctx)
        for _ in range(MAX_STEPS):
            _drawn(wizard, self._sleep, PAGE_WAIT)
            name = wizard.step()
            if _base(name) == "review":  # every step is filled: the rest (Submit) is mine
                out.steps.append(name)
                out.status = (
                    AttemptStatus.FILLED
                    if all(a.verified for a in out.audits)
                    else (AttemptStatus.NEEDS_REVIEW)
                )
                return out
            if "assessment" in name.lower():
                # a test the employer requires before the form goes on (Tyson: "You must complete
                # the assessment test"): mine to take, never the pipeline's
                out.stopped = f"{name}: a required assessment test - mine to take"
                return out
            if _base(name) not in KNOWN_STEPS:
                out.stopped = f"step not built yet: {name or 'unknown'}"
                return out
            result = self._step(wizard, ctx, draft)
            out.audits.extend(result.audits)
            out.steps.append(result.name)
            if result.problems:
                out.stopped = f"{result.name}: " + "; ".join(result.problems[:4])
                return out
            moved = _press_past_duplicates(wizard, out, ctx.profile)
            for _ in range(FOLLOW_PASSES):
                if moved:
                    break
                # an answer may have made the page ask more (a second question about the year):
                # read it again, answer what is new, and press once more
                again = self._step(wizard, ctx, draft, FOLLOW_WAIT)
                seen = {a.key for a in out.audits}
                out.audits.extend(a for a in again.audits if a.key not in seen)
                if again.problems:
                    out.stopped = f"{result.name}: " + "; ".join(again.problems[:4])
                    return out
                moved = wizard.next()
            if not moved:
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

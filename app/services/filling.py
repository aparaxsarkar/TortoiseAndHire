"""What goes into each job's form, decided and ready to fill (roadmap 3.3b).

`FillService.plans()` takes every job with a stored form that I may still apply to, in the
queue's order, and runs `app.fillers.decide` on each question with the profile, the resume
chosen for the job and the usable drafted answers (mine when I edited or approved one, else
a drafted one that passed the fact-check). The result is a `JobPlan`: one `Decision` per
question. Nothing is written anywhere and nothing is sent: a plan holds values only in
memory (`Decision.values`, repr-hidden); `summary` and `reasons` report counts and the
employer's own question text, never a value.
"""

from __future__ import annotations

import collections
import datetime as dt
import re
import uuid
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.applying import FieldAudit, FieldKind, LiveQuestion, PlanField
from app.cover.letter import Header, Letter, render_text
from app.db.repositories.cover import CoverRepository
from app.db.repositories.drafts import DraftRepository, DraftWork
from app.db.session import session_scope
from app.drafting.answers import with_name
from app.drafting.questions import classify
from app.fillers import (
    Decision,
    FillContext,
    Outcome,
    Question,
    decide,
    decide_all,
    question_from_stored,
)
from app.fillers.ashby import education_fields
from app.fillers.greenhouse import standard_extras
from app.fillers.mapper import COVER_SOURCE, EDUCATION_KEY, WAITING_FOR_LETTER, is_take_home
from app.fillers.options import year_month
from app.profile import LoadedProfile
from app.profile.model import Profile
from app.resume_choice.policy import USE_JUDGE
from app.schemas.forms import FormQuestion
from app.services.cover_letters import build_header

SessionFactory = Callable[[], AbstractContextManager[Session]]


@dataclass(frozen=True)
class JobPlan:
    job_id: uuid.UUID
    company: str
    title: str
    ats: str
    resume_key: str
    questions: tuple[Question, ...]
    decisions: tuple[Decision, ...]
    # the job's finished cover letter (its letterhead, date and sign-off added), when it has one:
    # a file box gets it printed to a PDF when the job is filled (3.9b)
    cover: tuple[Header, Letter] | None = field(default=None, repr=False)
    # what the decisions were made with, kept to answer a question the page shows later
    context: FillContext | None = field(default=None, repr=False, compare=False)

    def of(self, outcome: Outcome) -> list[tuple[Question, Decision]]:
        return [
            (q, d)
            for q, d in zip(self.questions, self.decisions, strict=True)
            if d.outcome is outcome
        ]

    @property
    def review(self) -> list[tuple[Question, Decision]]:
        return self.of(Outcome.REVIEW)

    @property
    def only_take_homes(self) -> bool:
        """The only questions nothing can answer are exercises / samples of mine to do: the form
        is filled as far as it goes and left open (said 2026-12-15), not left waiting."""
        review = self.review
        return bool(review) and all(is_take_home(q) for q, _ in review)


class FillService:
    def __init__(
        self,
        loaded: LoadedProfile,
        *,
        session_factory: SessionFactory = session_scope,
        use_judge: bool = USE_JUDGE,
        today: Callable[[], dt.date] = dt.date.today,
    ) -> None:
        self._loaded = loaded
        self._session_factory = session_factory
        self._use_judge = use_judge
        self._today = today

    @property
    def profile(self) -> Profile:
        return self._loaded.profile

    def plans(self, *, ats: str | None = None, limit: int | None = None) -> list[JobPlan]:
        with self._session_factory() as session:
            repo = DraftRepository(session)
            work = [w for w in repo.with_forms() if ats is None or w.ats == ats]
            answers = repo.usable_answers()
            covers = CoverRepository(session)
            letters = covers.usable()
            tried = set(covers.by_job())
        if limit is not None:
            work = work[:limit]
        return [
            self._plan(w, answers.get(w.job_id, {}), letters.get(w.job_id), w.job_id in tried)
            for w in work
        ]

    def letter_only(self) -> list[uuid.UUID]:
        """The jobs, in the queue's order, whose **only** open question is the cover letter that
        is not written yet: a letter turns each into a complete form, so these get letters
        first (a letter for a form that has other gaps cannot get it filled)."""
        return [
            p.job_id
            for p in self.plans()
            if p.review and all(d.reason == WAITING_FOR_LETTER for _, d in p.review)
        ]

    def ready(self, limit: int) -> list[uuid.UUID]:
        """The first `limit` jobs, in the queue's order, whose form is complete and carries a
        cover letter: the ones about to be filled, whose letter must be the current one."""
        return [p.job_id for p in self.plans() if not p.review and p.cover is not None][:limit]

    def plan(self, job_id: uuid.UUID) -> JobPlan | None:
        return next((p for p in self.plans() if p.job_id == job_id), None)

    def _plan(
        self,
        work: DraftWork,
        answers: dict[str, str],
        found: tuple[str, list[str]] | None = None,
        tried: bool = False,
    ) -> JobPlan:
        key = (work.judged_resume if self._use_judge else None) or work.resume_key
        who = self._loaded.profile.personal
        name = who.full_name or f"{who.first_name} {who.last_name}"
        cover: tuple[Header, Letter] | None = None
        if found is not None:
            header = build_header(self._loaded.profile, work.company, work.title, self._today())
            letter = Letter(found[0], (found[1][0], found[1][1], found[1][2]))
            cover = (header, letter)
        ctx = FillContext(
            self._loaded.profile,
            work.company,
            work.title,
            str(self._loaded.resume_path(key)),
            {k: with_name(v, name) for k, v in answers.items()},
            work.ats,
            work.location,
            work.employment_type,
            render_text(*cover) if cover else "",
            cover is None and tried,
            transcript_path=str(self._loaded.document_path("transcript") or ""),
            form_keys=frozenset(str(q.get("key", "")) for q in work.questions),
        )
        questions = tuple(question_from_stored(q) for q in work.questions)
        return JobPlan(
            work.job_id, work.company, work.title, work.ats, key, questions,
            tuple(decide_all(questions, ctx)), cover, ctx,
        )  # fmt: skip


RESUME_SETTLE = 4.0  # seconds: Lever reads an uploaded resume and fills fields from it


def _uploads(q: Question, d: Decision, ats: str) -> bool:
    """A file the page takes a moment to show as attached (the resume; a cover letter PDF; a
    transcript): the read-back waits for it, or it reads the page before the file's name is
    there."""
    if q.key in ("resume", "_systemfield_resume"):
        return True
    return d.source in (COVER_SOURCE, "document:transcript") and _kind(q, ats) == "file"


def _selector(ats: str, key: str) -> str:
    """Where a question's input is on its ATS's page: Lever's keys are the inputs' names,
    Greenhouse's are their ids (a multi-select's id may or may not keep its trailing "[]")."""
    if ats == GREENHOUSE:
        if key.endswith("[]"):  # a multi-select: some forms keep the "[]" in the id, some drop it
            return f'[id="{key}"], [id="{key.removesuffix("[]")}"]'
        return f'[id="{key}"]'
    if ats == ASHBY:
        # (the input carries the question's id - or, in a survey or a place search, nothing: then
        # it is the box inside the question's own block)
        block = f'[data-field-path="{key}"]'
        return (
            f'[id="{key}"], {block} input:not([type=hidden]):not([type=checkbox])'
            f":not([type=radio]):not([type=file]), {block} textarea"
        )
    escaped = key.replace("\\", "\\\\").replace('"', '\\"')
    return f'[name="{escaped}"]'


LEVER_LOCATION_SUGGESTIONS = ".dropdown-location"
LEVER_SURVEY_COUNTRY = "select.candidate-location"
LEVER = "lever"
_US_NAMES = {"us", "usa", "u s", "u s a", "united states", "united states of america", "america"}


def _country_option(country: str | None) -> str | None:
    """The profile's country as a country list spells it ("USA" is "United States")."""
    if not country:
        return None
    plain = re.sub(r"[^a-z]+", " ", country.lower()).strip()
    return "United States" if plain in _US_NAMES else country.strip()


GREENHOUSE = "greenhouse"
ASHBY = "ashby"
ASHBY_OPTION = "[role=option]"  # its dropdown and search results
ASHBY_RESUME_SETTLE = 3.0  # seconds: Ashby reads an uploaded resume and fills fields from it
# a question's whole block on an Ashby page: where a Yes / No, a dropdown or a group of ticks lives
_ASHBY_BLOCK = ':is(.ashby-application-form-field-entry, fieldset):has(> label[for="{key}"])'
GREENHOUSE_RESUME_SETTLE = 2.0  # seconds for the upload to finish


def _kind(q: Question, ats: str = "lever") -> FieldKind:
    if ats == ASHBY:
        if q.is_file:
            return "file"
        if "date" in q.field_types or (  # (forms stored before the marker: by the label)
            not q.options
            and "textarea" not in q.field_types  # (a long box is words, whatever it asks about)
            and re.search(r"\bdate\b|when (can|could|would) you (start|begin)", q.label, re.I)
        ):
            return "date"
        if (
            "location" in q.field_types
            or q.key == "_systemfield_location"
            or (  # (forms stored before the marker: a place search by what it asks)
                not q.options
                and "textarea" not in q.field_types
                and re.search(
                    r"(current|your)\s+location|where are you (currently )?(located|based)"
                    r"|^location\??$",
                    q.label,
                    re.I,
                )
            )
        ):
            return "autocomplete"
        if q.multi:
            return "picks"
        if q.options:
            return "pick"
        if "textarea" in q.field_types:
            return "textarea"
        return "phone" if re.search(r"phone|mobile", q.label, re.I) else "text"
    if ats == GREENHOUSE:
        if "input_file" in q.field_types and (q.is_file or q.key in ("resume", "cover_letter")):
            return "file"
        if q.key == "phone":
            return "phone"
        if q.multi:
            return "comboboxes"
        if q.options:
            return "combobox"
        return "textarea" if "textarea" in q.field_types else "text"
    if q.key == "location":  # Lever's "Current location" keeps only a suggestion it offered
        return "autocomplete"
    if q.is_file:
        return "file"
    if q.multi:
        return "choices"
    if q.options:
        return "choice"
    return "textarea" if "textarea" in q.field_types else "text"


def us_date(text: str) -> str:
    """A date as a person types it into Ashby's date box (MM/DD/YYYY): the profile's
    "2027-05-17" or "2027-05" (the 1st) or "May 2027"; text that isn't a date stays as it is."""
    if m := re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", text.strip()):
        return f"{int(m[2]):02d}/{int(m[3]):02d}/{m[1]}"
    ym = year_month(text)
    if ym and ym[1]:
        return f"{ym[1]:02d}/01/{ym[0]}"
    return text


def _ashby_fields(
    q: Question, d: Decision, profile: Profile | None, settle: float
) -> list[PlanField]:
    """One question's fields on an Ashby page. Education History is a set of boxes, written
    entry by entry; everything else is one field found by the question's own id."""
    if q.key == EDUCATION_KEY:
        return [
            PlanField(
                extra.key,
                extra.label,
                selector,
                extra.kind,
                extra.source,
                extra.value,
                alternatives=extra.alternatives,
                search=extra.search,
                searches=extra.searches,
                suggestions=ASHBY_OPTION if extra.kind == "combobox" else "",
                optional=True,
                reveal=extra.reveal,
                base=extra.base,
            )
            for selector, extra in (education_fields(profile) if profile else [])
        ]
    kind = _kind(q, ASHBY)
    selector = (
        _ASHBY_BLOCK.format(key=q.key)
        if kind in ("pick", "picks")
        else f'{_ASHBY_BLOCK.format(key=q.key)} input[role="combobox"]'
        if kind == "autocomplete"
        else f"{_ASHBY_BLOCK.format(key=q.key)} input.ashby-application-form-input-date, "
        f'[id="{q.key}"]'  # (or the plain box, where the question is just text)
        if kind == "date"
        else _selector(ASHBY, q.key)
    )
    return [
        PlanField(
            q.key,
            q.label[:90],
            selector,
            kind,
            d.source,
            us_date(d.value) if kind == "date" else d.value,
            settle=settle if _uploads(q, d, ASHBY) else 0.0,
            suggestions=ASHBY_OPTION if kind == "autocomplete" else "",
        )
    ]


def plan_fields(
    plan: JobPlan, profile: Profile | None = None
) -> tuple[list[PlanField], tuple[FieldAudit, ...]]:
    """The fields to write (in form order) and the questions the plan couldn't answer, audited
    as not written with their reason. Blank questions are simply not touched. For Greenhouse,
    the page's standard extras (city, self-identification) follow when a profile is given."""
    fields: list[PlanField] = []
    unanswered: list[FieldAudit] = []
    settle = {GREENHOUSE: GREENHOUSE_RESUME_SETTLE, ASHBY: ASHBY_RESUME_SETTLE}.get(
        plan.ats, RESUME_SETTLE
    )
    for q, d in zip(plan.questions, plan.decisions, strict=True):
        if d.outcome is Outcome.FILL and plan.ats == ASHBY:
            fields.extend(_ashby_fields(q, d, profile, settle))
        elif d.outcome is Outcome.FILL:
            fields.append(
                PlanField(
                    q.key,
                    q.label[:90],
                    _selector(plan.ats, q.key),
                    _kind(q, plan.ats),
                    d.source,
                    d.value,
                    settle=settle if _uploads(q, d, plan.ats) else 0.0,
                    alternatives=d.alternatives,
                    suggestions=LEVER_LOCATION_SUGGESTIONS
                    if plan.ats != GREENHOUSE and q.key == "location"
                    else "",
                )
            )
        elif d.outcome is Outcome.REVIEW:
            unanswered.append(
                FieldAudit(
                    q.key,
                    q.label[:90],
                    _kind(q, plan.ats),
                    "-",
                    written=False,
                    verified=False,
                    problem=f"needs an answer: {d.reason}",
                )
            )
    if plan.ats == LEVER and profile is not None:
        # "What is your location?" above Lever's demographic surveys: a country list with no
        # name, not in the stored form; the country picked shows that country's survey
        country = _country_option(profile.personal.address.country)
        if country:
            fields.append(
                PlanField(
                    "candidate-location",
                    "What is your location?",
                    LEVER_SURVEY_COUNTRY,
                    "select",
                    "profile:personal.address.country",
                    country,
                    optional=True,
                )  # fmt: skip
            )
    if plan.ats == GREENHOUSE and profile is not None:
        have = {f.key for f in fields} | {q.key for q in plan.questions}
        for extra in standard_extras(profile):
            if extra.key in have:
                continue
            fields.append(
                PlanField(
                    extra.key,
                    extra.label,
                    _selector(plan.ats, extra.key),
                    extra.kind,
                    extra.source,
                    extra.value,
                    alternatives=extra.alternatives,
                    search=extra.search,
                    optional=True,
                    reveal=extra.reveal,
                    base=_selector(plan.ats, extra.base) if extra.base else "",
                    fallback=extra.fallback,
                    searches=extra.searches,
                )
            )
    return fields, tuple(unanswered)


def summary(plans: Sequence[JobPlan]) -> dict[str, int]:
    """Counts: forms, questions by outcome, forms with nothing left for me."""
    counts: collections.Counter[str] = collections.Counter()
    for p in plans:
        counts["forms"] += 1
        counts["forms_clean"] += not p.review
        for d in p.decisions:
            counts[d.outcome.value] += 1
    return dict(counts)


def reasons(plans: Sequence[JobPlan]) -> list[tuple[str, str, int, int]]:
    """What sends forms to review: (the employer's question text, why, how many questions,
    how many forms), most common first. Question text is the employer's, never mine."""
    seen: collections.Counter[tuple[str, str]] = collections.Counter()
    forms: dict[tuple[str, str], set[uuid.UUID]] = collections.defaultdict(set)
    for p in plans:
        for q, d in p.review:
            k = (q.label.strip()[:90], d.reason or "")
            seen[k] += 1
            forms[k].add(p.job_id)
    return [(label, why, n, len(forms[(label, why)])) for (label, why), n in seen.most_common()]


_LIVE_KINDS = {
    "text": ("input_text",),
    "textarea": ("textarea",),
    "yesno": ("multi_value_single_select",),
    "single": ("multi_value_single_select",),
    "multi": ("multi_value_multi_select",),
}


def follow_up(
    plan: JobPlan, profile: Profile | None
) -> Callable[[LiveQuestion], tuple[list[PlanField], FieldAudit | None]]:
    """What to do with a question the page shows that the stored form did not have (Ashby: some
    appear after an earlier answer). It is read like any other question: the same rules decide,
    a required one nothing answers is audited as needing me, an optional one is left alone."""

    def answer(live: LiveQuestion) -> tuple[list[PlanField], FieldAudit | None]:
        if plan.context is None or live.control == "other":
            return [], _needs_me(live, "a question the page showed that I can't read")
        stored = {
            "key": live.key,
            "label": live.label,
            "required": live.required,
            "field_types": list(_LIVE_KINDS[live.control]),
            "options": list(("Yes", "No") if live.control == "yesno" else live.options),
        }
        classified = classify(FormQuestion.model_validate(stored))
        q = question_from_stored({**stored, "kind": classified.kind.value})
        d = decide(q, plan.context)
        if d.outcome is Outcome.FILL and plan.ats != ASHBY:  # (Lever: found by its name)
            field = PlanField(
                q.key, q.label[:90], _selector(plan.ats, q.key), _kind(q, plan.ats), d.source,
                d.value,
            )  # fmt: skip
            return [field], None
        if d.outcome is Outcome.FILL:
            return _ashby_fields(q, d, profile, 0.0), None
        if d.outcome is Outcome.REVIEW:
            return [], _needs_me(live, f"needs an answer: {d.reason}")
        return [], None

    return answer


def _needs_me(live: LiveQuestion, problem: str) -> FieldAudit:
    return FieldAudit(
        live.key, live.label[:90], "text", "-", written=False, verified=False, problem=problem
    )

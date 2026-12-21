"""The applicant profile - `profile.yml` in the private directory, as types.

Pure data (ADR-0014): no I/O here, no settings, no DB. `loader.py` reads the
file; this module only says what a valid profile looks like.

Conventions shared by every field:

- `None` means *unknown*. In the YAML that's a `___` placeholder or a missing
  key. Downstream code treats unknown as "send this application to review",
  never as a default answer - so almost everything is optional here, and only
  the few fields the system cannot work without are required.
- `Answer` is a yes/no question (`yes`/`no` in YAML).
- `Text` accepts what a hand-edited YAML file naturally produces - `2027-05-15`
  (parsed as a date), `120000` (an int), `"4.0"` - and keeps it as the string
  you'd type into a form.
- `Choices` is an ordered dropdown fallback list; a single value is accepted
  as a one-item list.
- Every model forbids unknown keys, so a typo in the YAML is an error naming
  the field, not a silently ignored answer.
- A field declared with `_optional()` is genuinely optional (a portfolio link,
  a 4.0-scale GPA for a degree already on that scale): leaving it empty is not
  a gap, so it's left out of the loader's unknown-fields report.
"""

from __future__ import annotations

import datetime as dt
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator


def _to_text(value: Any) -> Any:
    if isinstance(value, dt.date | int | float) and not isinstance(value, bool):
        return value.isoformat() if isinstance(value, dt.date) else str(value)
    return value


def _to_choices(value: Any) -> Any:
    if isinstance(value, str):
        return [value]
    return value


OPTIONAL_MARK = "optional"


def _optional() -> Any:
    """A field that may stay empty without being reported as unknown."""
    return Field(default=None, json_schema_extra={OPTIONAL_MARK: True})


Text = Annotated[str, BeforeValidator(_to_text)]
Choices = Annotated[list[Text], BeforeValidator(_to_choices)]
Answer = bool | None
# Voluntary self-identification: a yes/no, or an explicit "decline".
EeoAnswer = bool | Literal["decline"] | None


class _Section(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Address(_Section):
    street: Text | None = None
    city: Text | None = None
    state: Choices | None = None
    postal_code: Text | None = None
    country: Text | None = None
    # metro areas I live in, as a form may name them ("New York"): "do you live in the
    # Bay Area or New York area?" is a yes when one of these is named
    metro_areas: Choices = Field(default_factory=list, json_schema_extra={OPTIONAL_MARK: True})


class Personal(_Section):
    first_name: Text
    last_name: Text
    full_name: Text | None = _optional()
    preferred_name: Text | None = _optional()
    pronouns: Text | None = None
    email: Text
    phone: Text
    phone_e164: Text | None = _optional()
    address: Address = Field(default_factory=Address)

    @field_validator("email")
    @classmethod
    def _looks_like_an_email(cls, value: str) -> str:
        # Never echo the value back - error messages may end up in logs.
        if "@" not in value or value.startswith("@") or value.endswith("@"):
            raise ValueError("not an email address")
        return value


class Links(_Section):
    linkedin: Text | None = None
    github: Text | None = None
    portfolio: Text | None = _optional()
    google_scholar: Text | None = _optional()


class WorkAuthorization(_Section):
    """Answered verbatim from the file, never inferred (ADR-0014 §4)."""

    us_citizen: Answer = None
    citizenship: Text | None = None
    authorized_us: Answer = None
    require_sponsorship_now_or_future: Answer = None
    require_sponsorship_now: Answer = None
    require_sponsorship_future: Answer = None
    # "Will you require us to start an immigration case / file a petition (e.g. H-1B)?" - a
    # different question from "sponsorship for employment authorization": what I need is the
    # employer behind my OPT / CPT, not a petition
    require_h1b_petition: Answer = None
    status: Text | None = None
    status_dropdown_labels: Choices = Field(default_factory=list)
    status_if_none: Literal["review"] = "review"
    # free text for a box that asks to explain / describe the work authorization or the
    # sponsorship need (e.g. when it starts); written by me, used verbatim
    status_note: Text | None = _optional()
    ead_start: Text | None = None
    ead_end: Text | None = None
    stem_opt_eligible: Answer = None
    requires_cpt: Answer = None
    us_citizen_or_lpr: Answer = None
    us_person_itar: Answer = None
    # `no` / `none`, or the clearance level held.
    hold_clearance: bool | Text | None = None
    can_obtain_clearance: Answer = None
    can_provide_i9_docs: Answer = None
    other_countries: Choices = Field(default_factory=list)
    # "List the countries of which you are a citizen or permanent resident, and when you
    # obtained that status" (export-control text box): written by me, used verbatim
    citizenship_statement: Text | None = _optional()
    # "Are you a national, citizen or permanent resident of Cuba, Iran, North Korea, Syria ...?"
    # (export-control screening). Asked of everyone, so it's a stored answer, never inferred.
    embargoed_country_ties: Answer = _optional()


class Logistics(_Section):
    willing_to_relocate: Answer = None
    relocation_locations: Choices = Field(default_factory=list)
    onsite_ok: Text | None = None
    # Never used to filter a job out - only to answer "when can you start?".
    earliest_start_date: Text | None = None
    earliest_start_internship: Text | None = None
    # How to answer "How did you hear about this job?" - the wording to use. Left out, the
    # filler says "Job board" (or the nearest neutral option); it never claims a referral.
    how_heard: Text | None = _optional()


class Compensation(_Section):
    salary_expectation: Text | None = None


class PreviousEmployer(_Section):
    names: Choices = Field(min_length=1)
    worked_here_before: bool


class Education(_Section):
    school: Text
    school_dropdown_labels: Choices = Field(default_factory=list)
    school_if_none: Text | None = _optional()
    school_other_text: Text | None = _optional()
    degree: Text
    degree_dropdown_labels: Choices = Field(default_factory=list)
    major: Text
    major_dropdown_labels: Choices = Field(default_factory=list)
    gpa: Text | None = None
    gpa_scale: Text | None = None
    gpa_4_scale: Text | None = _optional()
    start: Text | None = None
    end: Text | None = None
    end_is_expected: bool = False
    end_alt: Text | None = _optional()


class Experience(_Section):
    company: Text
    title: Text
    location: Text | None = _optional()  # a form's "Location" box for this job
    start: Text | None = None
    end: Text | None = None
    current: bool = False
    # The only facts about this job that drafted answers may use.
    bullets: list[Text] = Field(default_factory=list)


class Eeo(_Section):
    gender: Text | None = None
    pronouns: Text | None = None
    race_ethnicity: Text | None = None
    race_dropdown_labels: Choices = Field(default_factory=list)
    hispanic_latino: EeoAnswer = None
    sexual_orientation: Choices | None = None
    lgbtq: EeoAnswer = None
    transgender: EeoAnswer = None  # "Are you transgender?": true / false / decline (never inferred)
    veteran_status: EeoAnswer = None
    disability_status: EeoAnswer = None
    age: int | None = None  # "What is your current age?": the option whose range holds it
    communities: Choices | None = None  # "Which communities do you belong to?" (multi-select)


ResumeKey = Literal["sde", "ml", "cv", "research"]
RESUME_KEYS: tuple[ResumeKey, ...] = ("sde", "ml", "cv", "research")


class Resumes(_Section):
    """Paths relative to the private directory. The loader checks they exist."""

    sde: Text
    ml: Text
    cv: Text
    research: Text
    # Never uploaded: the fact source for drafted answers and tailoring.
    master: Text

    def by_key(self) -> dict[str, str]:
        return {
            "sde": self.sde,
            "ml": self.ml,
            "cv": self.cv,
            "research": self.research,
            "master": self.master,
        }


class Documents(_Section):
    """Other files a form may ask for, relative to the private directory (checked to exist):
    `transcript` - an academic transcript, uploaded only where a form has a transcript box."""

    transcript: Text | None = _optional()


class LongAnswers(_Section):
    mode: Literal["generate_per_job"] = "generate_per_job"
    notes: Text | None = _optional()

    @field_validator("notes")
    @classmethod
    def _blank_is_none(cls, value: str | None) -> str | None:
        return value if value and value.strip() else None


class ExamScores(_Section):
    """Standardised-test scores forms ask for. Each is the score as I'd write it (a number) or
    "none" for a test I never took; one left out is a question I haven't answered (review)."""

    sat: Text | None = None
    act: Text | None = None
    gre: Text | None = None


class StandingAnswer(_Section):
    """One recurring question and my answer to it, in my own words - for the ones the
    structured fields above don't cover (an AI-notetaker consent, a "have you read the
    privacy notice" tick box). `matches` is matched case-insensitively as a *substring* of
    the question's label; `answer` is written as is - for a choice, it is matched against
    the options (the option that equals it, else the one that starts with it)."""

    matches: Text = Field(min_length=3)
    answer: Text
    # what to pick when the question is a list of options and `answer` (a sentence) can't be
    # one of them ("Sometimes, not regularly" -> "Yes")
    choice: Text | None = _optional()
    # only for this employer's forms (a part of its name, any case): "Are you open to relocation?"
    # is a list of Twitch's cities there and a plain Yes / No on every other form
    company: Text | None = _optional()


class Profile(_Section):
    version: int
    personal: Personal
    links: Links = Field(default_factory=Links)
    countries_to_work_in: Choices = Field(default_factory=list)
    work_authorization: WorkAuthorization = Field(default_factory=WorkAuthorization)
    logistics: Logistics = Field(default_factory=Logistics)
    compensation: Compensation = Field(default_factory=Compensation)
    previous_employers: list[PreviousEmployer] = Field(default_factory=list)
    worked_here_before_default: bool = False
    education: list[Education] = Field(default_factory=list)
    experience: list[Experience] = Field(default_factory=list)
    skills: dict[str, list[Text]] = Field(default_factory=dict)
    eeo: Eeo = Field(default_factory=Eeo)
    resumes: Resumes
    documents: Documents = Field(default_factory=Documents)
    long_answers: LongAnswers = Field(default_factory=LongAnswers)
    standing_answers: list[StandingAnswer] = Field(default_factory=list)
    exam_scores: ExamScores = Field(default_factory=ExamScores)

"""What each application question is, and which ones a model drafts (roadmap 2.6).

Measured on the 150 best-fit Greenhouse forms (2026-11-28): every form asks for
name / email / phone / resume; most for LinkedIn, a website, GPA, how you heard
about the job; 96 have a cover-letter field (2 required); about 1 in 10 asks an
open question ("Why Anthropic?", "Describe a project where you used NLP...").

Only one kind is ever drafted here:

- `ESSAY` - an open question.

A `COVER_LETTER` is recognised but **never drafted here** (3.9b): the cover letter pipeline
(`app/cover/`, `app/services/cover_letters.py`) writes every letter, optional ones too.

Everything else is filled from `profile.yml` in Phase 3 or goes to review, never
to a model - work authorization, sponsorship, citizenship, clearance, legal and
demographic questions above all (ADR-0014: verbatim from the profile, never
inferred) - and a human check ("to prevent automated applications, solve for
X") is never answered by the system at all (no CAPTCHA solving, ADR-0014).
The order of the checks in `_kind` is the order of precedence.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from enum import StrEnum

from app.schemas.forms import FormQuestion

CLASSIFIER_VERSION = "2026-12-27.a"


class Kind(StrEnum):
    HUMAN_CHECK = "human_check"  # "to prevent automated applications, solve...": always the user's
    FILE = "file"  # an upload: the resume
    COVER_LETTER = "cover_letter"
    FOLLOW_UP = "follow_up"  # "If yes, please specify" - depends on another answer
    ELIGIBILITY = "eligibility"  # authorization, sponsorship, legal, demographic: profile or review
    CHOICE = "choice"  # a select: mapped to the profile in Phase 3
    NOTE = "note"  # "Additional information", "Anything else?" - optional, left empty
    ESSAY = "essay"  # an open question: drafted
    PROFILE = "profile"  # a fact the profile holds: name, GPA, graduation date, links...
    OTHER = "other"  # short text nothing recognises: review in Phase 3


DRAFTED = frozenset({Kind.ESSAY})

# Greenhouse's single-line text box stops at this many characters, and its API doesn't say so
# (seen on the page, 2026-12-16).
GREENHOUSE_LINE_CHARS = 255

_I = re.IGNORECASE
_HUMAN_CHECK = re.compile(
    r"automated|\bbots?\b|not a robot|are you (?:a )?human|captcha|solve for|prove you", _I
)
_PRIVACY_NOTICE = re.compile(r"privacy (?:notice|policy|statement)", _I)
_RESUME = re.compile(r"\b(?:resume|résumé|cv|curriculum vitae|transcript)\b", _I)
_COVER_LETTER = re.compile(r"\bcover[\s-]?letter\b", _I)
# "If yes, please specify", "If so, what are the dates?" depend on an earlier answer; "If Acme
# didn't exist, what would you build?" is an open question of its own.
_FOLLOW_UP = re.compile(
    r"^\W*(?:if\s+(?:yes|no|so|not|other|applicable|you (?:answered|selected|chose|checked|said)"
    r"|your answer|the answer|selected|checked)\b|please specify\b|please explain\W*$|other\W*$"
    r"|specify\b)"
    r"|^\W*\(?[a-z]\)\s*other\b"
    # more about an option picked in the question before: never an essay
    r"|\b(?:option|choice)s? you (?:have )?(?:selected|chose|checked) above\b"
    r"|^\W*please (?:provide|share|give) (?:additional|more|further) (?:details?|information),? "
    r"if (?:appropriate|applicable)\W*$",
    _I,
)
_ELIGIBILITY = re.compile(
    r"authori[sz]|sponsor|\bvisa\b|citizen|clearance|\bexport\b|\bitar\b|immigration"
    r"|green card|permanent resident|u\.?s\.? person|criminal|convicted|felony|background check"
    r"|non[\s-]?compet|non[\s-]?solicit|agreement with|restrict|pending\b.*\baction|civil action"
    r"|lawsuit|business activit|conflict of interest|relatives?\b|related to any|family member"
    r"|government (?:official|employee)|debarred|essential functions|accommodation|disabilit"
    r"|veteran|gender|\brace\b|ethnic|hispanic|latin[oax]|sexual orientation|transgender"
    # (a survey's own wording: "Which categories describe you?", "... (LGB) community?")
    r"|categories describe you|\blgb(?:tq?\w*)?\b|lesbian|bisexual"
    r"|legally|eligib|age 18|18 years|over the age|drug test|do business with",
    _I,
)
_SELECT = ("multi_value_single_select", "multi_value_multi_select")
_NOTE = re.compile(
    r"^\W*(?:(?:any |is there )?(?:additional (?:information|comments|details)|anything else)\b"
    r"|(?:other links|extra|comments?|notes?|other)\W*$)",
    _I,
)
# Profile facts phrased like questions ("How did you hear about this job?"),
# checked before the essay phrasings.
_PROFILE_FIRST = re.compile(
    r"hear about|heard about|referr|\baddress\b|salary|\bzip\b|postal code", _I
)
# Phrasings that open an essay question, checked before the profile words
# ("What makes you uniquely qualified for this role?" mentions no profile fact).
_ESSAY_START = re.compile(
    r"^\W*(?:why\b|describe|tell us|tell me|explain|share\b|walk us|give (?:us )?an example"
    r"|in your own words|in (?:a few|\d+(?:\s*[-–]\s*\d+)?|one|two|three) (?:sentences|words)"
    r"|what (?:makes|will you bring|would you bring|do you want|excites|interests|motivates"
    r"|draws|attracts|are you (?:most )?(?:excited|passionate|proud|looking)|is (?:a|one|the)"
    r" (?:project|time|challenge|accomplishment))"
    r"|how (?:have|do|did|would|are) you|please (?:describe|share|tell|explain)"
    r"|please provide (?:us with )?(?:a |an |\d|two|three)?\s*(?:summary|example|description"
    r"|short|brief|statement)|we look for|(?:first|second|third|fourth) example)",
    _I,
)
_PROFILE = re.compile(
    r"\bname\b|e-?mail|phone|linkedin|github|website|portfolio|\burl\b|\blinks?\b|address"
    r"|\bcity\b|\bstate\b|\bzip\b|postal|country|located|location|reside|\bgpa\b|\bgrades?\b"
    r"|\bsat\b|\bact\b|\bgre\b|\bscores?\b|degree|\bmajor\b|field of study|discipline"
    r"|school|university|college|graduat|start(?:ing)? date|earliest|availab|when can you"
    r"|salary|compensation|\bpay\b|hourly|expectations|hear about|heard about|referr|source"
    r"|current (?:company|employer|title)|previous employer|employment history|years of"
    r"|pronoun|language|relocat|on-?site|commute|notice period|timeline|deadline|time ?zone"
    r"|start (?:working|work)|begin|graduation",
    _I,
)
_WORDS = re.compile(r"(\d{2,4})\s*(?:-|–|to)?\s*(\d{2,4})?\s*words?", _I)
_CHARS = re.compile(r"(\d{2,5})\s*(?:-|–|to)?\s*(\d{2,5})?\s*(?:characters|chars)\b", _I)


@dataclass(frozen=True)
class Classified:
    question: FormQuestion
    kind: Kind
    max_words: int | None = None
    max_chars: int | None = None

    @property
    def drafted_by_default(self) -> bool:
        """An essay always; a cover letter never (the cover letter pipeline writes those)."""
        return self.kind is Kind.ESSAY


def _limit(pattern: re.Pattern[str], text: str) -> int | None:
    match = pattern.search(text)
    if not match:
        return None
    return max(int(n) for n in match.groups() if n)


def _kind(q: FormQuestion) -> Kind:
    label = q.label
    types = set(q.field_types)
    text_field = bool(types & {"textarea", "input_text"})
    if _HUMAN_CHECK.search(label) and not (
        len(q.options) == 1 and _PRIVACY_NOTICE.search(label)  # a privacy notice, not a bot test
    ):
        return Kind.HUMAN_CHECK
    if _COVER_LETTER.search(label):
        return Kind.COVER_LETTER
    # A file upload - unless the label opens an essay that merely mentions the resume
    # ("Tell us one thing that's not on your resume ...").
    asks_essay = text_field and bool(_ESSAY_START.search(label))
    if (_RESUME.search(label) and not asks_essay) or not (text_field or types & set(_SELECT)):
        return Kind.FILE
    if _ELIGIBILITY.search(label):
        return Kind.ELIGIBILITY
    if _FOLLOW_UP.search(label):
        return Kind.FOLLOW_UP
    if types & set(_SELECT):
        return Kind.CHOICE
    if _NOTE.search(label):
        return Kind.NOTE
    if _PROFILE_FIRST.search(label):
        return Kind.PROFILE
    if _ESSAY_START.search(label):
        return Kind.ESSAY
    if _PROFILE.search(label):
        return Kind.PROFILE
    return Kind.ESSAY if "textarea" in types else Kind.OTHER


def classify(question: FormQuestion) -> Classified:
    text = f"{question.label} {question.description or ''}"
    return Classified(
        question,
        _kind(question),
        max_words=_limit(_WORDS, text),
        max_chars=_limit(_CHARS, text),
    )


def in_its_box(c: Classified, ats: str) -> Classified:
    """The question with the limit of the box it is typed into, when the ATS has one that the
    question's own words don't mention."""
    types = set(c.question.field_types)
    if ats != "greenhouse" or "input_text" not in types or "textarea" in types:
        return c
    return replace(c, max_chars=min(c.max_chars or GREENHOUSE_LINE_CHARS, GREENHOUSE_LINE_CHARS))


def to_draft(questions: Iterable[FormQuestion]) -> list[Classified]:
    """The questions a model drafts, in form order."""
    return [c for question in questions if (c := classify(question)).drafted_by_default]

"""One application attempt's vocabulary (roadmap 3.1).

- `AttemptStatus` and which moves between statuses are allowed (`can_move`).
- `PlanField`: one field to fill - where it is on the page, what kind it is, where its
  value came from (`source`), and the value itself. The value is held in memory only: it is
  left out of `repr`, and nothing here can turn it into a log line.
- `FieldAudit`: what is recorded about a field - name, kind, source, whether it was
  written and read back right, and how long the value was - **never the value** (field
  names only, ADR-0014). `verify` decides "read back right".
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

# "select" is one named dropdown; "choice" is a single choice the page may draw as a dropdown
# *or* as radio buttons, and "choices" several ticked boxes (Lever draws both from one input
# name). Their value is the option's text; "choices" joins several with a newline.
# "autocomplete" is a box that only keeps what is picked from its suggestions (Lever's location):
# the value is typed, then the matching suggestion (`PlanField.suggestions`) is chosen.
# "combobox" / "comboboxes" are Greenhouse's custom dropdowns (one / several chosen): the value
# is the option's text ("comboboxes" joins several with a newline); `alternatives` are other
# wordings of the same answer, tried in order when the page's options don't carry `value`;
# `search` is text typed first when the options come from a search (a city). "phone" is a phone
# box that reformats what is typed: compared by its digits. "pick" / "picks" are Ashby's one /
# several answers to a question, the control (Yes / No buttons, a dropdown, radios, ticks)
# found on the page; the value is the option's text. "date" is typed, month / day / year.
FieldKind = Literal[
    "text",
    "textarea",
    "select",
    "checkbox",
    "file",
    "choice",
    "choices",
    "autocomplete",
    "combobox",
    "comboboxes",
    "phone",
    "pick",
    "picks",
    "date",
]


class ValueTooLong(ValueError):
    """The answer is longer than its box takes: it is not typed at all, so no cut-off sentence
    is ever left to be sent."""

    def __init__(self, room: int) -> None:
        super().__init__(f"longer than the box takes ({room} characters)")


class AttemptStatus(StrEnum):
    QUEUED = "queued"
    FILLED = "filled"  # every field written and read back
    NEEDS_REVIEW = "needs_review"  # something unverified, unmapped or a human check: me
    SUBMITTED = "submitted"  # the confirmation page was captured
    FAILED = "failed"
    SKIPPED = "skipped"


_MOVES: dict[AttemptStatus, frozenset[AttemptStatus]] = {
    AttemptStatus.QUEUED: frozenset(
        {
            AttemptStatus.FILLED,
            AttemptStatus.NEEDS_REVIEW,
            AttemptStatus.FAILED,
            AttemptStatus.SKIPPED,
        }
    ),
    AttemptStatus.FILLED: frozenset(
        {
            AttemptStatus.NEEDS_REVIEW,
            AttemptStatus.SUBMITTED,
            AttemptStatus.FAILED,
            AttemptStatus.SKIPPED,  # I read the form and closed it: not applying
        }
    ),
    AttemptStatus.NEEDS_REVIEW: frozenset(
        {
            AttemptStatus.FILLED,
            AttemptStatus.SUBMITTED,
            AttemptStatus.SKIPPED,
            AttemptStatus.FAILED,
        }
    ),
    AttemptStatus.SUBMITTED: frozenset(),  # done: an application that went out stays out
    AttemptStatus.FAILED: frozenset({AttemptStatus.QUEUED}),  # a retry
    AttemptStatus.SKIPPED: frozenset({AttemptStatus.QUEUED}),
}


def can_move(now: AttemptStatus, then: AttemptStatus) -> bool:
    return then in _MOVES[now]


@dataclass(frozen=True)
class PlanField:
    """One field to fill. `value` stays in memory: it is not in `repr`."""

    key: str  # a short name for the audit, e.g. "first_name", "q_why"
    label: str  # what the page calls it
    selector: str
    kind: FieldKind
    source: str  # "profile:personal.first_name" | "answer:q_why" | "resume:sde" | "constant"
    value: str = field(repr=False)  # a file field's value is the path; a checkbox's "true"/"false"
    settle: float = (
        0.0  # seconds to let the page settle after writing (Lever parses an uploaded resume)
    )
    suggestions: str = ""  # an "autocomplete" field: the selector of the suggestion items
    alternatives: tuple[str, ...] = field(default=(), repr=False)  # other wordings, best first
    search: str = ""  # a "combobox" whose options are searched for: what to type first
    optional: bool = False  # not on every form: skipped, not failed, when the page lacks it
    # a field in a repeatable entry (a second job, a second school): the selector of the
    # "add another" button that makes the entry, pressed until the field is on the page; and
    # `base`, the same field in the first entry - a page without that doesn't ask for this one
    reveal: str = ""
    base: str = ""
    # a "combobox" with a search: what to search for instead when nothing matched the first
    # time (a school that isn't on the list: "Other")
    fallback: str = ""
    # ... and other names to search for first, in order (the school's other names)
    searches: tuple[str, ...] = field(default=(), repr=False)


@dataclass(frozen=True)
class FieldAudit:
    """What is recorded about one field: never its value, only that it was written and checked."""

    key: str
    label: str
    kind: FieldKind
    source: str
    written: bool
    verified: bool
    length: int | None = None  # characters in the value (not the value)
    problem: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "kind": self.kind,
            "source": self.source,
            "written": self.written,
            "verified": self.verified,
            "length": self.length,
            "problem": self.problem,
        }


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _words(text: str) -> str:
    """For comparing a dropdown's wording with ours: case and spacing ignored, and "&" is the
    word "and" ("Electrical & Computer Engineering" is "Electrical and Computer Engineering"),
    and punctuation is only a gap ("Example University-North" is "Example University - North")."""
    spaced = "".join(ch if ch.isalnum() else " " for ch in text.replace("&", " and ").lower())
    return " ".join(spaced.split())


def _digits(text: str) -> str:
    return "".join(ch for ch in text if ch.isdigit())


def verify(plan: PlanField, got: str | None) -> bool:
    """Does what the page holds now equal what was meant to be written?

    Text ignores whitespace differences (a browser may fold newlines); a select compares
    case-insensitively; a checkbox compares true / false; a file compares the file's name.
    """
    if got is None:
        return False
    if plan.kind == "file":
        mine = plan.value.rsplit("/", 1)[-1]
        # (a page may list several attached files, one to a line: mine is among them)
        return any(line.strip().rsplit("/", 1)[-1] == mine for line in got.splitlines())
    if plan.kind == "phone":
        return _digits(got) == _digits(plan.value) and bool(_digits(got))
    if plan.kind in ("combobox", "pick"):
        shown = _words(got)
        wanted = [_words(w) for w in (plan.value, *plan.alternatives) if w.strip()]
        # the option the page offers may add words to ours ("Bachelor's" -> "Bachelor's Degree")
        return bool(shown) and any(shown == w or shown.startswith(w + " ") for w in wanted)
    if plan.kind in ("comboboxes", "picks"):
        want = {_squash(v).lower() for v in plan.value.split("\n") if v.strip()}
        return {_squash(v).lower() for v in got.split("\n") if v.strip()} == want
    if plan.kind == "autocomplete":
        # the page keeps the suggestion's own wording ("New Brunswick, NJ, USA"): the place
        # I meant is what comes before the first comma
        place = _squash(plan.value.split(",")[0]).lower()
        return bool(place) and _squash(got).lower().startswith(place)
    if plan.kind == "checkbox":
        return got.lower() == plan.value.lower()
    if plan.kind in ("select", "choice"):
        return _squash(got).lower() == _squash(plan.value).lower()
    if plan.kind == "choices":
        want = {_squash(v).lower() for v in plan.value.split("\n") if v.strip()}
        return {_squash(v).lower() for v in got.split("\n") if v.strip()} == want
    # (a text question the page drew as a list holds one of the other wordings)
    return any(_squash(got) == _squash(w) for w in (plan.value, *plan.alternatives))


@dataclass(frozen=True)
class LiveQuestion:
    """A question the page shows that the stored form did not have (Ashby shows some only after
    an earlier answer: "if you need sponsorship, describe your status"). Read from the page."""

    key: str  # the field's id on the page
    label: str
    required: bool
    control: Literal["text", "textarea", "yesno", "single", "multi", "other"]
    options: tuple[str, ...] = ()

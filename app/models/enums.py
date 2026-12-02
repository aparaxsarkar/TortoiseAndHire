"""Closed value sets used by the schema.

Each is stored as plain text with a DB `CHECK` constraint (see `enum_check`),
not a Postgres native ENUM type — native enums are painful to alter later. The
Python enum is the single source of truth; the Pydantic schemas (day 4+) reuse
these same classes.
"""

from __future__ import annotations

import enum

from sqlalchemy import CheckConstraint


class JobStatus(str, enum.Enum):
    OPEN = "open"
    CLOSED = "closed"
    UNKNOWN = "unknown"


class RunStatus(str, enum.Enum):
    RUNNING = "running"
    SUCCESS = "success"
    PARTIAL = "partial"
    FAILED = "failed"
    SKIPPED = "skipped"


class RunTrigger(str, enum.Enum):
    MANUAL_API = "manual_api"
    CLI = "cli"
    SCHEDULED = "scheduled"


class NetworkingStatus(str, enum.Enum):
    NONE = "none"
    IN_PROGRESS = "in_progress"
    CONTACT_MADE = "contact_made"
    REFERRAL = "referral"


class ApplicationOutcome(str, enum.Enum):
    NONE = "none"
    OA = "oa"
    SCREEN = "screen"
    ONSITE = "onsite"
    OFFER = "offer"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"
    GHOSTED = "ghosted"


class UpdatedVia(str, enum.Enum):
    API = "api"
    ADMIN_UI = "admin_ui"
    EXCEL_IMPORT = "excel_import"
    REVIEW = "review"  # the laptop's review page (roadmap 2.7, ADR-0011 addendum 2026-12-01)
    AUTOAPPLY = "autoapply"  # the apply worker (roadmap 3.1, ADR-0011 addendum 2026-12-02)


class PacketStatus(str, enum.Enum):
    """Mirrors `app.packets.Status` (a test keeps them equal)."""

    READY = "ready"
    REVIEW = "review"
    BLOCKED = "blocked"
    SKIPPED = "skipped"


class JudgeStatus(str, enum.Enum):
    """What the resume judge (roadmap 2.5b) did with a packet. NULL = not judged yet."""

    JUDGED = "judged"  # the model scored the shortlisted resumes
    SINGLE = "single"  # one distinct resume on the shortlist - nothing to choose, no call
    NO_POSTING = "no_posting"  # the posting has no text to judge against - no call
    NOT_SENT = "not_sent"  # a resume failed the contact-details check - nothing sent
    FAILED = "failed"  # the call failed, was refused, or its answer was unusable


class DraftStatus(str, enum.Enum):
    """Mirrors `app.drafting.answers.AnswerStatus` (a test keeps them equal)."""

    OK = "ok"
    REVIEW = "review"
    FAILED = "failed"


class AttemptStatus(str, enum.Enum):
    """Where one application attempt stands (roadmap 3.1). Mirrored by `app.applying.types`."""

    QUEUED = "queued"
    FILLED = "filled"  # every field written and read back
    NEEDS_REVIEW = "needs_review"  # something unverified, unmapped or a human check: me
    SUBMITTED = "submitted"  # the confirmation page was captured
    FAILED = "failed"
    SKIPPED = "skipped"


class LlmCallStatus(str, enum.Enum):
    """`app.llm.Outcome` plus `pending` (a batch item not back yet)."""

    PENDING = "pending"
    OK = "ok"
    REFUSED = "refused"
    ERROR = "error"


class IngestionStage(str, enum.Enum):
    FETCH = "fetch"
    PARSE = "parse"
    VALIDATE = "validate"
    IDENTITY = "identity"
    RELEVANCE = "relevance"
    PERSIST = "persist"


def values(e: type[enum.Enum]) -> tuple[str, ...]:
    return tuple(str(member.value) for member in e)


def enum_check(column: str, e: type[enum.Enum], name: str) -> CheckConstraint:
    """A `CHECK (column IN (...))` constraint listing every member of `e`."""
    allowed = ", ".join(f"'{v}'" for v in values(e))
    return CheckConstraint(f"{column} IN ({allowed})", name=name)

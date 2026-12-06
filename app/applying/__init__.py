"""The apply worker's pure parts (roadmap 3.1, 3.2): what an attempt is, what a fill plan is, how
a written field is checked, how a human check is noticed and waited out, and the browser port -
no database, no browser library, no I/O of its own.
"""

from app.applying.challenge import (
    Challenge,
    ChallengeKind,
    FrameInfo,
    PageSignals,
    detect,
)
from app.applying.driver import (
    AttemptSpec,
    Driver,
    DriveResult,
    HumanCheckPolicy,
)
from app.applying.fill import fill_form
from app.applying.mail import MailRow, MailUnavailable
from app.applying.ports import (
    Browser,
    FormPage,
    Mailbox,
    Notifier,
    SecretStore,
    WorkdaySession,
    WorkdayWizard,
)
from app.applying.types import (
    AttemptStatus,
    FieldAudit,
    FieldKind,
    LiveQuestion,
    PlanField,
    can_move,
    verify,
)

__all__ = [
    "AttemptSpec",
    "AttemptStatus",
    "Browser",
    "Challenge",
    "ChallengeKind",
    "DriveResult",
    "Driver",
    "FieldAudit",
    "FieldKind",
    "FormPage",
    "FrameInfo",
    "MailRow",
    "MailUnavailable",
    "Mailbox",
    "HumanCheckPolicy",
    "Notifier",
    "PageSignals",
    "LiveQuestion",
    "PlanField",
    "SecretStore",
    "WorkdaySession",
    "WorkdayWizard",
    "can_move",
    "detect",
    "fill_form",
    "verify",
]

"""Resume selection (roadmap 2.2): which resume fits a posting, and why.

Pure - no DB, no services, no network; imports only the profile's types.
"""

from app.resume_choice.chooser import (
    DEFAULT,
    DESCRIPTION_MIN,
    RULES_VERSION,
    SHORTLIST_SIZE,
    Basis,
    Choice,
    choose,
)
from app.resume_choice.signals import (
    DESCRIPTION_RULES,
    TITLE_RULES,
    Signal,
    Tier,
    Where,
    description_signals,
    title_signals,
)

__all__ = [
    "DEFAULT",
    "DESCRIPTION_MIN",
    "DESCRIPTION_RULES",
    "RULES_VERSION",
    "SHORTLIST_SIZE",
    "TITLE_RULES",
    "Basis",
    "Choice",
    "Signal",
    "Tier",
    "Where",
    "choose",
    "description_signals",
    "title_signals",
]

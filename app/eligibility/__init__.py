"""The eligibility gate (roadmap 2.1): does a posting's legal requirement rule me out?

Pure - no DB, no services, no network; imports only the profile's types.
"""

from app.eligibility.gate import (
    BLOCKING,
    RULES_VERSION,
    Eligibility,
    Finding,
    Status,
    Verdict,
    check,
)
from app.eligibility.phrases import Family, Mention, find_mentions, sentences

__all__ = [
    "BLOCKING",
    "RULES_VERSION",
    "Eligibility",
    "Family",
    "Finding",
    "Mention",
    "Status",
    "Verdict",
    "check",
    "find_mentions",
    "sentences",
]

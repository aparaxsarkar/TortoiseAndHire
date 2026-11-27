"""The fit score (roadmap 2.3): how good a bet a posting is, and why.

Pure - no DB, no services, no network; reads the profile's types and the
resume choice (2.2).
"""

from app.fit.level import (
    Degree,
    Level,
    highest_degree,
    required_degree,
    required_years,
    title_level,
)
from app.fit.score import (
    RULES_VERSION,
    WEIGHTS,
    Band,
    Dimension,
    Fit,
    FitProfile,
    band,
    rank,
    score,
)
from app.fit.skills import (
    VOCABULARY,
    Mention,
    Segment,
    Term,
    posting_mentions,
    profile_terms,
    segments,
)

__all__ = [
    "RULES_VERSION",
    "VOCABULARY",
    "WEIGHTS",
    "Band",
    "Degree",
    "Dimension",
    "Fit",
    "FitProfile",
    "Level",
    "Mention",
    "Segment",
    "Term",
    "band",
    "highest_degree",
    "posting_mentions",
    "profile_terms",
    "rank",
    "required_degree",
    "required_years",
    "score",
    "segments",
    "title_level",
]

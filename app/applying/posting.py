"""Is the posting still there? (found 2026-12-07)

A posting taken down does not always say so to the job APIs: its apply link redirects to the
company's careers home (SpaceX: `boards.greenhouse.io/spacex/jobs/...` -> `spacex.com/careers`,
whose only "location" is a list of countries), or the ATS shows its own "job not found" page
(Ashby, Lever, Greenhouse). Filling such a page times out on every field and the attempt landed
in my review list. Pure: what the tab shows -> why the posting is gone, or None.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from app.applying.challenge import PageSignals

GONE = "posting_gone"

# the words an ATS shows in place of a posting that is no longer there
_GONE_TEXT = re.compile(
    r"\bjob not found\b|\bposting not found\b|couldn.t find anything here"
    r"|(job|position|posting|role) (you are looking for )?(is|has been) "
    r"(no longer|closed|removed|filled)"
    r"|no longer (accepting applications|available|open)|this job (has )?(expired|closed)",
    re.I,
)


def _site(url: str) -> str:
    """The registrable part of a host: `job-boards.greenhouse.io` and `boards.greenhouse.io`
    are both `greenhouse.io`."""
    host = (urlparse(url).hostname or "").lower()
    parts = host.split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def posting_gone(asked: str, signals: PageSignals) -> str | None:
    """Why the page in the tab is not the posting's form any more, or None when it may be."""
    landed = signals.url
    if landed and _site(landed) and _site(asked) and _site(landed) != _site(asked):
        return f"{GONE}: the link now leads to {_site(landed)}"
    head = f"{signals.title}\n{signals.text[:600]}"
    if _GONE_TEXT.search(head):
        return f"{GONE}: the page says the job is no longer there"
    return None

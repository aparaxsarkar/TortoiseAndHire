"""Recognise the four supported ATSs from a link.

Pure string work, shared by `scripts/discover_boards.py` (which board does this
apply link belong to?) and `SimplifySource` (is this posting one a board adapter
already fetches?).
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, unquote, urlsplit

_GREENHOUSE_RE = re.compile(
    r"(?:boards|job-boards)\.greenhouse\.io/"
    r"(?:embed/job_(?:board|app)(?:/js)?\?(?:[^#]*&)?for=)?([A-Za-z0-9_-]+)"
)
# EU-hosted boards (job-boards.eu.greenhouse.io, jobs.eu.lever.co) are served by
# different API hosts the adapters don't call, so only the global hosts match.
_LEVER_RE = re.compile(r"//jobs\.lever\.co/([A-Za-z0-9_.-]+)")
_ASHBY_RE = re.compile(r"jobs\.ashbyhq\.com/([^/?#]+)")
_WORKDAY_JOBS_RE = re.compile(
    r"([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([A-Za-z0-9_-]+)"
)
_WORKDAY_SITE_RE = re.compile(
    r"(wd\d+)\.myworkdaysite\.com/(?:[a-z]{2}-[A-Z]{2}/)?recruiting/([a-z0-9-]+)/([A-Za-z0-9_-]+)"
)
# Path segments that sit where a board name would but aren't one.
_NOT_A_GREENHOUSE_BOARD = {"embed"}
_NOT_A_WORKDAY_SITE = {"wday"}


def board_from_url(url: str) -> tuple[str, str] | None:
    """An apply / careers link -> `(source slug, target)`, or None if it isn't one
    of the four supported ATSs. Targets use the `config/sources.yml` spelling."""
    if m := _GREENHOUSE_RE.search(url):
        token = m.group(1).lower()
        return None if token in _NOT_A_GREENHOUSE_BOARD else ("greenhouse", token)
    if m := _LEVER_RE.search(url):
        return "lever", m.group(1).lower()
    if m := _ASHBY_RE.search(url):
        name = unquote(m.group(1)).strip()
        return ("ashby", name) if name else None
    if m := _WORKDAY_JOBS_RE.search(url):
        tenant, shard, site = m.groups()
        return (
            None if site.lower() in _NOT_A_WORKDAY_SITE else ("workday", f"{tenant}:{shard}:{site}")
        )
    if m := _WORKDAY_SITE_RE.search(url):
        shard, tenant, site = m.groups()
        return "workday", f"{tenant}:{shard}:{site}"
    return None


_ATS_HOST_RE = re.compile(
    r"(^|\.)(greenhouse\.io|lever\.co|ashbyhq\.com|myworkdayjobs\.com|myworkdaysite\.com)$"
)
# Query keys that mark a posting embedded on a company's own careers page but
# hosted by an ATS ("careers.acme.com/jobs?gh_jid=123" is a Greenhouse job).
_EMBED_KEYS = ("gh_jid", "ashby_jid", "lever-via")


def is_ats_hosted(url: str) -> bool:
    """True for any link served by Greenhouse / Lever / Ashby / Workday - on
    their own domains (any region) or embedded via a job-id parameter. The
    board's name may not be recoverable from an embedded link."""
    parts = urlsplit(url.strip())
    if _ATS_HOST_RE.search((parts.hostname or "").lower()):
        return True
    query = {k.lower() for k in parse_qs(parts.query)}
    return any(key in query for key in _EMBED_KEYS)

"""SimplifyJobs listings adapter - postings that live *off* the four ATSs.

The community-maintained SimplifyJobs repos publish every listing as one public
JSON file:
`https://raw.githubusercontent.com/SimplifyJobs/{repo}/dev/.github/scripts/listings.json`
-> `[{id, company_name, title, url, locations, active, is_visible, date_posted,
sponsorship, category, degrees, terms?, source, ...}]`. A target is the repo name
(`New-Grad-Positions`, `Summer2027-Internships`) or a full listings URL.

Only **active, visible postings whose link is not ATS-hosted** are yielded:
Google, Meta, Apple, Amazon, Microsoft, TikTok and companies on SmartRecruiters /
Workable / iCIMS / Oracle .... Anything on Greenhouse / Lever / Ashby / Workday -
including a Greenhouse job embedded on a company page (`?gh_jid=`) - is skipped,
because the board adapters fetch those directly; one job never arrives twice.

The lists carry no description: relevance is judged on title + location, and
`source_metadata` keeps the list's own `sponsorship` label for the eligibility
gate (roadmap 2.1).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import AsyncIterator
from typing import Any, ClassVar

from app.core.logging import get_logger
from app.core.rate_limit import TokenBucket
from app.schemas.canonical import CanonicalPosting, RawPosting
from app.sources.base import BaseSource, SourceQuery
from app.sources.boards import is_ats_hosted
from app.sources.errors import SourcePayloadError
from app.sources.http import HttpClient

log = get_logger("sources.simplify")

LISTINGS_URL = (
    "https://raw.githubusercontent.com/SimplifyJobs/{repo}/dev/.github/scripts/listings.json"
)


def _listings_url(target: str) -> str:
    text = target.strip()
    return text if text.startswith("https://") else LISTINGS_URL.format(repo=text)


def _posted(value: Any) -> dt.datetime | None:
    if isinstance(value, int | float) and value > 0:
        return dt.datetime.fromtimestamp(value, tz=dt.UTC)
    return None


def _wanted(item: Any) -> bool:
    return (
        isinstance(item, dict)
        and item.get("active") is True
        and item.get("is_visible", True) is not False
        and bool(item.get("url"))
        and not is_ats_hosted(str(item["url"]))
    )


class SimplifySource(BaseSource):
    slug: ClassVar[str] = "simplify"

    def _make_http(self) -> HttpClient:
        # Two ~13 MB files per run: generous timeout, no need for speed.
        return HttpClient(rate_limit=TokenBucket(rate=1.0, capacity=2.0), timeout=120.0)

    async def fetch(self, query: SourceQuery) -> AsyncIterator[RawPosting]:
        for target in query.targets:
            items = await self._http.get_json(_listings_url(target))
            if not isinstance(items, list):
                raise SourcePayloadError(f"simplify {target!r}: expected a JSON list")
            kept = 0
            for item in items:
                if not _wanted(item):
                    continue
                kept += 1
                yield RawPosting(
                    source_slug=self.slug,
                    fetched_at=dt.datetime.now(tz=dt.UTC),
                    source_url=str(item["url"]),
                    payload={**item, "_list": target},
                )
            log.info("sources.simplify.listed", target=target, total=len(items), off_ats=kept)

    def parse(self, raw: RawPosting) -> CanonicalPosting:
        p = raw.payload
        posting_id = p.get("id")
        url = p.get("url")
        if not posting_id or not url:
            raise SourcePayloadError(f"simplify listing missing id/url: {p.get('title')!r}")

        locations = [str(loc) for loc in p.get("locations") or [] if loc]
        remote = True if any("remote" in loc.lower() for loc in locations) else None
        return CanonicalPosting(
            source_slug=self.slug,
            source_job_id=str(posting_id),
            url=str(url),
            company_name=p.get("company_name") or "",
            title=p.get("title") or "",
            location_raw="; ".join(locations) or None,
            remote=remote,
            employment_type="Internship" if p.get("terms") else None,
            posted_at=_posted(p.get("date_posted")),
            source_metadata={
                "simplify_list": p.get("_list"),
                "sponsorship": p.get("sponsorship"),
                "category": p.get("category"),
                "degrees": p.get("degrees") or [],
                "terms": p.get("terms") or [],
                "origin": p.get("source"),
                "company_url": p.get("company_url"),
            },
        )

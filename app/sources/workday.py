"""Workday careers adapter.

Workday has no single universal API - every tenant differs by **shard**
(`wd1`/`wd3`/`wd5`/...) and **site** (`External`, `NVIDIAExternalCareerSite`,
`jobs`, ...). So a target is `"<tenant>:<shard>:<site>"` (or the full
`.../wday/cxs/<tenant>/<site>` URL), configured in `config/sources.yml`.

Two calls per posting:
  1. `POST {base}/jobs`  body `{"appliedFacets":{}, "limit":20, "offset":0, "searchText":""}`
     -> `{"total": N, "jobPostings": [{title, externalPath, locationsText,
     postedOn, bulletFields}]}`. `limit` must be <= 20; page by `offset`.
     `postedOn` is a localised string, not a date. Only the first page's
     `total` is real - later pages say `total: 0`.
  2. `GET {base}{externalPath}` -> `{"jobPostingInfo": {id, jobDescription, location,
     additionalLocations, startDate, timeType, remoteType, ...}, "hiringOrganization": {...}}`.

A detail GET that fails is isolated: the posting is still yielded with just the
list fields, and `parse()` falls back to the req id + a built URL for identity.
The detail GET is also skipped when the caller's `SourceQuery.wanted_title`
says the title is already a reject - at ~1,600 tenants that is most of the
calls a run would otherwise make. Those postings are yielded list-fields-only.

Incremental runs stop paging after the first page on which *every* posting is
either already stored (`SourceQuery.is_known`, keyed tenant|site|externalPath)
or older than `SourceQuery.since` by its `postedOn` ("Posted Today" / "Posted
Yesterday" / "Posted 3 Days Ago" / "Posted 30+ Days Ago"). Workday lists
newest-first, so the genuinely new postings come first. The "known" test is what
keeps this short: `postedOn` is only whole days - and some tenants leave it
empty or put a location in it - so by date alone a tenant posting hundreds a day
would be re-read for two days' worth every run.
"""

from __future__ import annotations

import datetime as dt
import math
import re
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

import httpx

from app.core.logging import get_logger
from app.core.rate_limit import TokenBucket
from app.schemas.canonical import CanonicalPosting, RawPosting
from app.sources._html import html_to_text
from app.sources.base import BaseSource, SourceQuery
from app.sources.errors import SourceError, SourcePayloadError
from app.sources.http import USER_AGENT, HttpClient

log = get_logger("sources.workday")

_PAGE = 20  # Workday returns nothing for limit > 20
# Per target. Listing is cheap (20 per call, and details are only fetched for
# wanted titles), so the cap is only a guard against a runaway tenant.
_MAX_POSTINGS = 2000
_LIST_BODY: dict[str, Any] = {"appliedFacets": {}, "limit": _PAGE, "offset": 0, "searchText": ""}
_URL_RE = re.compile(
    r"https?://(?P<tenant>[^./]+)\.(?P<shard>wd\d+)\.myworkdayjobs\.com/wday/cxs/[^/]+/(?P<site>[^/?#]+)"
)
_REQ_TAIL_RE = re.compile(r"_([A-Za-z0-9][A-Za-z0-9-]*)$")
_DAYS_AGO_RE = re.compile(r"posted\s+(\d+)(\+?)\s+days?\s+ago", re.IGNORECASE)


def _age_days(posted_on: Any) -> int | None:
    """Workday's `postedOn` -> whole days ago, or None if unreadable.
    "30+ Days Ago" is 31: older than anything an incremental run asks for."""
    text = str(posted_on or "").strip().lower()
    if text == "posted today":
        return 0
    if text == "posted yesterday":
        return 1
    match = _DAYS_AGO_RE.search(text)
    if match is None:
        return None
    return int(match.group(1)) + (1 if match.group(2) else 0)


def _max_age_days(since: dt.datetime | None) -> int | None:
    if since is None:
        return None
    return math.ceil((dt.datetime.now(tz=dt.UTC) - since).total_seconds() / 86400)


def _seen_key(board: _Board, item: dict[str, Any]) -> str:
    return f"{board.tenant}|{board.site}|{item.get('externalPath') or ''}"


def _past_new(
    board: _Board,
    postings: list[dict[str, Any]],
    max_age: int | None,
    is_known: Callable[[str], bool] | None,
) -> bool:
    """True when nothing on this page is new: each posting is known or too old."""

    def _old(item: dict[str, Any]) -> bool:
        if max_age is not None:
            age = _age_days(item.get("postedOn"))
            if age is not None and age > max_age:
                return True
        return (
            is_known is not None
            and bool(item.get("externalPath"))
            and is_known(_seen_key(board, item))
        )

    return (max_age is not None or is_known is not None) and all(_old(p) for p in postings)


@dataclass(frozen=True, slots=True)
class _Board:
    tenant: str
    shard: str
    site: str

    @property
    def base(self) -> str:
        return f"https://{self.tenant}.{self.shard}.myworkdayjobs.com/wday/cxs/{self.tenant}/{self.site}"

    def posting_url(self, external_path: str) -> str:
        return f"https://{self.tenant}.{self.shard}.myworkdayjobs.com/{self.site}{external_path}"


def _parse_target(target: str) -> _Board:
    text = target.strip()
    match = _URL_RE.match(text)
    if match:
        return _Board(match["tenant"], match["shard"], match["site"])
    parts = [part.strip() for part in text.split(":")]
    if len(parts) == 3 and all(parts):
        return _Board(parts[0], parts[1], parts[2])
    raise SourceError(
        "workday target must be 'tenant:shard:site' "
        f"(e.g. 'nvidia:wd5:NVIDIAExternalCareerSite') or the wday/cxs API URL; got {target!r}"
    )


def _req_id(payload: dict[str, Any]) -> str | None:
    for bullet in payload.get("bulletFields") or []:
        if isinstance(bullet, str) and bullet.strip():
            return bullet.strip()
    match = _REQ_TAIL_RE.search(payload.get("externalPath") or "")
    return match.group(1) if match else None


def _parse_date(value: Any) -> dt.datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00")).replace(tzinfo=dt.UTC)
    except ValueError:
        return None


def _remote(remote_type: Any, location: str | None) -> bool | None:
    text = str(remote_type or "").lower()
    if "remote" in text:
        return True
    if "site" in text:  # "onSite" / "On-site"
        return False
    if location and "remote" in location.lower():
        return True
    return None


@dataclass(frozen=True, slots=True)
class Probe:
    """One plain answer of a posting's own address: status, where it redirected, the JSON."""

    status: int | None  # None: no answer at all
    location: str | None = None
    body: dict[str, Any] | None = None


class WorkdaySource(BaseSource):
    slug: ClassVar[str] = "workday"
    seen_key_fields: ClassVar[tuple[str, ...]] = ("_tenant", "_site", "externalPath")

    def _make_http(self) -> HttpClient:
        return HttpClient(rate_limit=TokenBucket(rate=5.0, capacity=10.0))

    async def fetch(self, query: SourceQuery) -> AsyncIterator[RawPosting]:
        for target in query.targets:
            board = _parse_target(target)
            seen = 0
            offset = 0
            total: int | None = None
            max_age = _max_age_days(query.since)
            while seen < _MAX_POSTINGS:
                page = await self._http.post_json(
                    f"{board.base}/jobs", json_body={**_LIST_BODY, "offset": offset}
                )
                postings = page.get("jobPostings") or []
                if not postings:
                    break
                if offset == 0 and isinstance(page.get("total"), int):
                    # Only the first page carries the real total; later pages
                    # report `total: 0`, which once stopped paging at 40.
                    total = page["total"]
                for item in postings:
                    if seen >= _MAX_POSTINGS:
                        log.warning(
                            "sources.workday.capped",
                            target=target,
                            cap=_MAX_POSTINGS,
                            total=total,
                        )
                        return
                    seen += 1
                    wanted = query.wanted_title is None or query.wanted_title(
                        str(item.get("title") or "")
                    )
                    yield await self._one(board, item, fetch_detail=wanted)
                offset += len(postings)
                if len(postings) < _PAGE or (total is not None and offset >= total):
                    break
                if _past_new(board, postings, max_age, query.is_known):
                    log.debug("sources.workday.past_new", target=target, offset=offset)
                    break

    async def _one(
        self, board: _Board, item: dict[str, Any], *, fetch_detail: bool = True
    ) -> RawPosting:
        external_path = item.get("externalPath") or ""
        detail: dict[str, Any] | None = None
        if external_path and fetch_detail:
            try:
                detail = await self._http.get_json(f"{board.base}{external_path}")
            except SourceError as exc:
                log.warning(
                    "sources.workday.detail_failed",
                    tenant=board.tenant,
                    path=external_path,
                    error=str(exc),
                )
        return RawPosting(
            source_slug=self.slug,
            fetched_at=dt.datetime.now(tz=dt.UTC),
            source_url=board.posting_url(external_path) if external_path else "",
            payload={
                **item,
                "_detail": detail,
                "_tenant": board.tenant,
                "_shard": board.shard,
                "_site": board.site,
            },
        )

    def parse(self, raw: RawPosting) -> CanonicalPosting:
        p = raw.payload
        board = _Board(p["_tenant"], p["_shard"], p["_site"])
        external_path = p.get("externalPath") or ""
        info: dict[str, Any] = (p.get("_detail") or {}).get("jobPostingInfo") or {}
        org: dict[str, Any] = (p.get("_detail") or {}).get("hiringOrganization") or {}

        native_id = info.get("id") or _req_id(p)
        url = info.get("externalUrl") or (board.posting_url(external_path) if external_path else "")
        if not native_id and not url:
            raise SourcePayloadError(f"workday posting has no id and no path: {p.get('title')!r}")

        location = info.get("location") or p.get("locationsText")
        html = info.get("jobDescription")
        return CanonicalPosting(
            source_slug=self.slug,
            source_job_id=str(native_id) if native_id else None,
            url=url,
            company_name=board.tenant.replace("-", " ").title(),
            title=info.get("title") or p.get("title") or "",
            location_raw=location,
            location_country=(info.get("country") or {}).get("descriptor"),
            remote=_remote(info.get("remoteType") or p.get("remoteType"), location),
            employment_type=info.get("timeType"),
            description_html=html,
            description_text=html_to_text(html),
            posted_at=_parse_date(info.get("startDate")),
            source_metadata={
                "workday_tenant": board.tenant,
                "workday_shard": board.shard,
                "workday_site": board.site,
                "workday_req_id": _req_id(p),
                "external_path": external_path,
                "remote_type": info.get("remoteType") or p.get("remoteType"),
                "additional_locations": info.get("additionalLocations") or [],
                "hiring_organization": org.get("name"),
            },
        )

    async def probe(self, payload: Mapping[str, Any]) -> Probe:
        """Ask the posting's own job-detail address once, following no redirect - the way to
        tell a posting that is gone from Workday being away (3.8c). One request, an honest
        user agent, never retried: the caller decides what an unclear answer means."""
        try:
            board = _Board(str(payload["_tenant"]), str(payload["_shard"]), str(payload["_site"]))
            url = board.base + str(payload["externalPath"])
        except KeyError:
            return Probe(None)
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Accept-Language": "en-US",
        }
        try:
            async with httpx.AsyncClient(follow_redirects=False, timeout=20.0) as client:
                answer = await client.get(url, headers=headers)
        except httpx.HTTPError:
            return Probe(None)
        body: dict[str, Any] | None = None
        if answer.status_code == 200:
            try:
                parsed = answer.json()
                body = parsed if isinstance(parsed, dict) else None
            except ValueError:
                body = None
        return Probe(answer.status_code, answer.headers.get("location"), body)

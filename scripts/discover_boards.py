"""Find ATS boards to scan and add the live ones to `config/sources.yml`
(roadmap step 1.3).

    python -m scripts.discover_boards              # default lists -> validate -> merge
    python -m scripts.discover_boards --dry-run    # report only, write nothing
    python -m scripts.discover_boards --list URL   # another listing (repeatable)
    python -m scripts.discover_boards --from FILE  # extra careers URLs, one per line
    python -m scripts.discover_boards --hn-threads 12  # more HN months (0 = none)
    python -m scripts.discover_boards --prune      # also drop configured boards that 404

Candidates come from apply links: the public, community-maintained SimplifyJobs
new-grad and internship lists by default (their `listings.json`), the links
companies post in the monthly Hacker News "Ask HN: Who is hiring?" threads
(read through HN's public Algolia API - mostly startups), plus any careers URLs
you pass with `--from`. Only the *board* is taken from a link -
the adapters then scan every posting on that board, not just the listed one.

Every candidate is checked against the same public endpoint its adapter reads
(an honest User-Agent, rate-limited, nothing else sent). A board that answers is
added; a 404 is dropped; a timeout / 5xx / 429 is "unreachable" - not added if
new, kept if already configured. Existing entries are never removed unless
`--prune` is given and they 404.
"""

from __future__ import annotations

import argparse
import asyncio
import html
import json
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from urllib.parse import unquote

import httpx
import yaml

from app.core.config import get_settings
from app.core.rate_limit import TokenBucket
from app.sources.errors import SourceAuthError, SourceError, SourcePayloadError
from app.sources.http import HttpClient

SIMPLIFY = "https://raw.githubusercontent.com/SimplifyJobs/{repo}/dev/.github/scripts/listings.json"
DEFAULT_LISTS = tuple(
    SIMPLIFY.format(repo=repo)
    for repo in ("New-Grad-Positions", "Summer2027-Internships", "Summer2026-Internships")
)
SLUGS = ("greenhouse", "lever", "ashby", "workday")
HN_SEARCH = "https://hn.algolia.com/api/v1/search_by_date"
HN_ITEM = "https://hn.algolia.com/api/v1/items/{id}"
HN_THREAD_PREFIX = "Ask HN: Who is hiring?"
DEFAULT_HN_THREADS = 6

Verdict = Literal["ok", "dead", "unreachable"]

# --- extracting a board from an apply link -----------------------------------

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


def board_key(slug: str, target: str) -> str:
    """Identity for de-duplication: Ashby names and Workday sites are matched
    case-insensitively by their APIs, so two spellings are one board."""
    return f"{slug}|{target.lower()}"


def urls_from_listing(payload: Any) -> list[str]:
    """A SimplifyJobs-style `listings.json` (a list of objects with `url`) -> urls.
    Inactive postings are included: a company that hired before has a live board."""
    if not isinstance(payload, list):
        raise ValueError("expected a JSON list of postings")
    return [item["url"] for item in payload if isinstance(item, dict) and item.get("url")]


_HREF_RE = re.compile(r'href="([^"]+)"')
_BARE_URL_RE = re.compile(r"https?://[^\s<>\"')]+")


def urls_from_hn_item(item: Any) -> list[str]:
    """An HN item (a "Who is hiring?" story with its comments) -> every link in
    the top-level comments, which are the companies' own posts."""
    urls: list[str] = []
    for child in (item or {}).get("children") or []:
        text = html.unescape((child or {}).get("text") or "")
        urls.extend(_HREF_RE.findall(text))
        urls.extend(_BARE_URL_RE.findall(text))
    return urls


def hn_thread_ids(search: Any, threads: int) -> list[str]:
    hits = (search or {}).get("hits") or []
    ids = [h["objectID"] for h in hits if str(h.get("title", "")).startswith(HN_THREAD_PREFIX)]
    return ids[:threads]


def urls_from_text(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]


def extract_boards(urls: Iterable[str]) -> dict[str, list[str]]:
    """De-duplicated boards per source, first spelling wins, sorted."""
    seen: set[str] = set()
    boards: dict[str, list[str]] = {slug: [] for slug in SLUGS}
    for url in urls:
        found = board_from_url(url)
        if found is None:
            continue
        slug, target = found
        key = board_key(slug, target)
        if key not in seen:
            seen.add(key)
            boards[slug].append(target)
    return {slug: sorted(targets, key=str.lower) for slug, targets in boards.items()}


# --- checking a board answers -------------------------------------------------


def _probe(slug: str, target: str) -> tuple[str, str, Any | None]:
    """(method, url, json body) for the cheapest call the adapter would make."""
    if slug == "greenhouse":
        return "GET", f"https://boards-api.greenhouse.io/v1/boards/{target}", None
    if slug == "lever":
        return "GET", f"https://api.lever.co/v0/postings/{target}?mode=json&limit=1", None
    if slug == "ashby":
        return "GET", f"https://api.ashbyhq.com/posting-api/job-board/{target}", None
    if slug == "workday":
        tenant, shard, site = target.split(":")
        base = f"https://{tenant}.{shard}.myworkdayjobs.com/wday/cxs/{tenant}/{site}"
        body = {"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""}
        return "POST", f"{base}/jobs", body
    raise ValueError(f"unknown source {slug!r}")


async def check_board(http: HttpClient, slug: str, target: str) -> Verdict:
    method, url, body = _probe(slug, target)
    try:
        if method == "GET":
            await http.get_json(url)
        else:
            await http.post_json(url, json_body=body)
    except SourceAuthError:
        return "dead"  # Workday answers a removed site with 401/403 on some tenants
    except SourcePayloadError:
        return "dead"  # 404 / 4xx / not JSON
    except SourceError:
        return "unreachable"  # timeout, 5xx, 429 - try again another day
    return "ok"


def make_http() -> HttpClient:
    return HttpClient(
        rate_limit=TokenBucket(rate=8.0, capacity=8.0), timeout=15.0, retry_attempts=2
    )


async def check_all(
    boards: dict[str, list[str]],
    *,
    http_factory: Callable[[], HttpClient] = make_http,
    concurrency: int = 8,
    progress: Callable[[str], None] | None = None,
) -> dict[str, dict[str, Verdict]]:
    """Check every board. One client (one rate limit) per source; sources run
    side by side because they are different hosts."""

    async def _one_source(slug: str, targets: list[str]) -> dict[str, Verdict]:
        http = http_factory()
        gate = asyncio.Semaphore(concurrency)

        async def _guarded(target: str) -> tuple[str, Verdict]:
            async with gate:
                return target, await check_board(http, slug, target)

        try:
            results = dict(await asyncio.gather(*(_guarded(t) for t in targets)))
        finally:
            await http.aclose()
        if progress:
            counts = {v: sum(1 for r in results.values() if r == v) for v in ("ok", "dead")}
            progress(f"{slug}: {len(targets)} checked, {counts['ok']} ok, {counts['dead']} dead")
        return results

    slugs = [slug for slug in SLUGS if boards.get(slug)]
    gathered: list[Awaitable[dict[str, Verdict]]] = [_one_source(s, boards[s]) for s in slugs]
    return dict(zip(slugs, await asyncio.gather(*gathered), strict=True))


# --- merging into config/sources.yml -----------------------------------------


@dataclass
class MergeReport:
    added: dict[str, list[str]] = field(default_factory=dict)
    pruned: dict[str, list[str]] = field(default_factory=dict)
    dead_kept: dict[str, list[str]] = field(default_factory=dict)


def merge(
    existing: dict[str, list[str]],
    verdicts: dict[str, dict[str, Verdict]],
    *,
    prune: bool,
) -> tuple[dict[str, list[str]], MergeReport]:
    """Existing entries stay (in their spelling) unless pruned; new entries are
    added only when they answered."""
    report = MergeReport()
    merged: dict[str, list[str]] = {}
    for slug in [*SLUGS, *(s for s in existing if s not in SLUGS)]:
        results = verdicts.get(slug, {})
        kept: list[str] = []
        seen: set[str] = set()
        for target in existing.get(slug, []):
            if results.get(target) == "dead":
                if prune:
                    report.pruned.setdefault(slug, []).append(target)
                    continue
                report.dead_kept.setdefault(slug, []).append(target)
            kept.append(target)
            seen.add(board_key(slug, target))
        for target, verdict in results.items():
            key = board_key(slug, target)
            if verdict == "ok" and key not in seen:
                kept.append(target)
                seen.add(key)
                report.added.setdefault(slug, []).append(target)
        if kept:
            merged[slug] = sorted(kept, key=str.lower)
    return merged, report


def read_sources(path: Path) -> tuple[str, dict[str, list[str]]]:
    """(the leading comment block, `{slug: [targets]}`) from `config/sources.yml`."""
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    first_data = next(
        (i for i, line in enumerate(lines) if line.strip() and not line.startswith("#")),
        len(lines),
    )
    raw = yaml.safe_load(text) or {}
    sources = raw.get("sources") or {}
    targets = {slug: [str(t) for t in items or []] for slug, items in sources.items()}
    return "".join(lines[:first_data]), targets


def render_sources(header: str, version: str, sources: dict[str, list[str]]) -> str:
    body = yaml.safe_dump(
        {"version": version, "sources": sources},
        sort_keys=False,
        default_flow_style=False,
        allow_unicode=True,
        width=200,
    )
    return f"{header.rstrip()}\n\n{body}" if header.strip() else body


# --- CLI ----------------------------------------------------------------------


async def _fetch_listing(client: httpx.AsyncClient, url: str) -> list[str]:
    resp = await client.get(url)
    resp.raise_for_status()
    return urls_from_listing(resp.json())


async def _hn_urls(client: httpx.AsyncClient, threads: int) -> list[str]:
    resp = await client.get(
        HN_SEARCH,
        params={"tags": "story,author_whoishiring", "hitsPerPage": max(3 * threads, 10)},
    )
    resp.raise_for_status()
    urls: list[str] = []
    for thread_id in hn_thread_ids(resp.json(), threads):
        item = await client.get(HN_ITEM.format(id=thread_id))
        item.raise_for_status()
        urls.extend(urls_from_hn_item(item.json()))
    return urls


async def gather_candidates(
    lists: list[str], extra_files: list[Path], *, hn_threads: int = 0
) -> list[str]:
    urls: list[str] = []
    if lists or hn_threads:
        async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
            for listing in lists:
                try:
                    urls.extend(await _fetch_listing(client, listing))
                except (httpx.HTTPError, ValueError, json.JSONDecodeError) as exc:
                    print(f"skipped list {listing}: {type(exc).__name__}: {exc}")
            if hn_threads:
                try:
                    urls.extend(await _hn_urls(client, hn_threads))
                except (httpx.HTTPError, ValueError, KeyError) as exc:
                    print(f"skipped Hacker News: {type(exc).__name__}: {exc}")
    for path in extra_files:
        urls.extend(urls_from_text(path.read_text(encoding="utf-8")))
    return urls


async def run(
    *,
    sources_path: Path,
    lists: list[str],
    extra_files: list[Path],
    version: str,
    hn_threads: int = 0,
    prune: bool,
    dry_run: bool,
) -> int:
    header, existing = read_sources(sources_path)
    candidates = extract_boards(await gather_candidates(lists, extra_files, hn_threads=hn_threads))

    to_check: dict[str, list[str]] = {}
    for slug in SLUGS:
        keys = {board_key(slug, t) for t in existing.get(slug, [])}
        new = [t for t in candidates.get(slug, []) if board_key(slug, t) not in keys]
        to_check[slug] = (existing.get(slug, []) if prune else []) + new
        print(
            f"{slug}: {len(candidates.get(slug, []))} found, {len(new)} new, "
            f"{len(existing.get(slug, []))} configured"
        )

    verdicts = await check_all(to_check, progress=print)
    merged, report = merge(existing, verdicts, prune=prune)

    for slug in SLUGS:
        unreachable = [t for t, v in verdicts.get(slug, {}).items() if v == "unreachable"]
        print(
            f"{slug}: +{len(report.added.get(slug, []))} added, "
            f"-{len(report.pruned.get(slug, []))} pruned, {len(unreachable)} unreachable, "
            f"{len(merged.get(slug, []))} total"
        )
    for slug, targets in report.dead_kept.items():
        print(f"{slug}: configured but answering 404 (kept; --prune drops): {', '.join(targets)}")

    if dry_run:
        print("dry run - nothing written")
        return 0
    sources_path.write_text(render_sources(header, version, merged), encoding="utf-8")
    print(f"wrote {sources_path}")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Add live ATS boards to config/sources.yml.")
    parser.add_argument("--list", action="append", dest="lists", help="listings.json URL")
    parser.add_argument("--no-default-lists", action="store_true")
    parser.add_argument("--from", action="append", dest="extra", type=Path, default=[])
    parser.add_argument(
        "--hn-threads",
        type=int,
        default=DEFAULT_HN_THREADS,
        help=f"recent HN 'Who is hiring?' threads to read (default {DEFAULT_HN_THREADS}; 0 = none)",
    )
    parser.add_argument("--sources", type=Path, help="default: the configured sources file")
    parser.add_argument("--version", required=False, help="version string to write")
    parser.add_argument("--prune", action="store_true", help="drop configured boards that 404")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    lists = ([] if args.no_default_lists else list(DEFAULT_LISTS)) + (args.lists or [])
    sources_path = args.sources or Path(get_settings().sources_config_path)
    version = args.version or _today_version()
    raise SystemExit(
        asyncio.run(
            run(
                sources_path=sources_path,
                lists=lists,
                extra_files=args.extra,
                hn_threads=args.hn_threads,
                version=version,
                prune=args.prune,
                dry_run=args.dry_run,
            )
        )
    )


def _today_version() -> str:
    import datetime as dt

    return f"{dt.date.today().isoformat()}.boards"


if __name__ == "__main__":
    main()

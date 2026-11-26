from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx

from app.sources.http import HttpClient
from scripts.discover_boards import (
    board_from_url,
    check_all,
    extract_boards,
    gather_candidates,
    hn_thread_ids,
    merge,
    read_sources,
    render_sources,
    run,
    urls_from_hn_item,
    urls_from_listing,
    urls_from_text,
)
from scripts.run_ingestion import load_plan


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://boards.greenhouse.io/Acme/jobs/123", ("greenhouse", "acme")),
        ("https://job-boards.greenhouse.io/acme/jobs/123?gh_src=x", ("greenhouse", "acme")),
        ("https://boards.greenhouse.io/embed/job_app?for=acme&token=9", ("greenhouse", "acme")),
        ("https://boards.greenhouse.io/embed/job_app?token=9&for=acme", ("greenhouse", "acme")),
        ("https://jobs.lever.co/Acme/abc-def/apply", ("lever", "acme")),
        ("https://jobs.ashbyhq.com/Acme%20Labs/abc", ("ashby", "Acme Labs")),
        (
            "https://acme.wd5.myworkdayjobs.com/en-US/External/job/NY/SWE_R1",
            ("workday", "acme:wd5:External"),
        ),
        ("https://acme.wd1.myworkdayjobs.com/Careers/job/x", ("workday", "acme:wd1:Careers")),
        ("https://redhat.wd5.myworkdayjobs.com/jobs/job/x", ("workday", "redhat:wd5:jobs")),
        (
            "https://wd3.myworkdaysite.com/en-US/recruiting/acme/Jobs/job/x",
            ("workday", "acme:wd3:Jobs"),
        ),
    ],
)
def test_board_from_url_recognises_each_ats(url: str, expected: tuple[str, str]) -> None:
    assert board_from_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "https://www.google.com/about/careers/applications/jobs/results/1",
        "https://jobs.eu.lever.co/acme/abc",  # EU API host the adapter doesn't call
        "https://job-boards.eu.greenhouse.io/acme/jobs/1",  # same
        "https://boards.greenhouse.io/embed/job_board",  # no board named
        "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/External/jobs",
        "https://careers.acme.com/jobs?gh_jid=123",  # token not in the URL
    ],
)
def test_board_from_url_ignores_everything_else(url: str) -> None:
    assert board_from_url(url) is None


def test_extract_boards_dedupes_case_insensitively_first_spelling_wins() -> None:
    boards = extract_boards(
        [
            "https://jobs.ashbyhq.com/Acme/1",
            "https://jobs.ashbyhq.com/acme/2",
            "https://boards.greenhouse.io/zeta/jobs/1",
            "https://boards.greenhouse.io/alpha/jobs/2",
            "https://acme.wd5.myworkdayjobs.com/External/job/1",
            "https://acme.wd5.myworkdayjobs.com/external/job/2",
            "https://example.com/careers",
        ]
    )
    assert boards == {
        "greenhouse": ["alpha", "zeta"],
        "lever": [],
        "ashby": ["Acme"],
        "workday": ["acme:wd5:External"],
    }


def test_urls_from_listing_keeps_inactive_and_skips_rows_without_url() -> None:
    payload = [
        {"url": "https://a", "active": True},
        {"url": "https://b", "active": False},
        {"title": "no url"},
        "junk",
    ]
    assert urls_from_listing(payload) == ["https://a", "https://b"]
    with pytest.raises(ValueError):
        urls_from_listing({"not": "a list"})


def test_urls_from_text_skips_blanks_and_comments() -> None:
    assert urls_from_text("# mine\nhttps://a\n\n  https://b  \n") == ["https://a", "https://b"]


def _fast_http() -> HttpClient:
    return HttpClient(retry_attempts=1, retry_backoff=0.0)


@respx.mock
async def test_check_all_classifies_ok_dead_and_unreachable() -> None:
    gh = "https://boards-api.greenhouse.io/v1/boards"
    respx.get(f"{gh}/live").mock(return_value=httpx.Response(200, json={"name": "Live"}))
    respx.get(f"{gh}/gone").mock(return_value=httpx.Response(404, json={}))
    respx.get(f"{gh}/flaky").mock(return_value=httpx.Response(503))
    respx.get("https://api.lever.co/v0/postings/acme").mock(
        return_value=httpx.Response(200, json=[])
    )
    respx.get("https://api.ashbyhq.com/posting-api/job-board/Acme").mock(
        return_value=httpx.Response(200, json={"jobs": []})
    )
    respx.post("https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/External/jobs").mock(
        return_value=httpx.Response(200, json={"total": 0, "jobPostings": []})
    )
    respx.post("https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/Old/jobs").mock(
        return_value=httpx.Response(403)
    )

    verdicts = await check_all(
        {
            "greenhouse": ["live", "gone", "flaky"],
            "lever": ["acme"],
            "ashby": ["Acme"],
            "workday": ["acme:wd5:External", "acme:wd5:Old"],
        },
        http_factory=_fast_http,
    )
    assert verdicts == {
        "greenhouse": {"live": "ok", "gone": "dead", "flaky": "unreachable"},
        "lever": {"acme": "ok"},
        "ashby": {"Acme": "ok"},
        "workday": {"acme:wd5:External": "ok", "acme:wd5:Old": "dead"},
    }


def test_merge_adds_only_live_boards_and_keeps_existing_spelling() -> None:
    merged, report = merge(
        {"greenhouse": ["mine"], "ashby": ["Acme"]},
        {
            "greenhouse": {"new": "ok", "gone": "dead", "flaky": "unreachable"},
            "ashby": {"acme": "ok"},  # same board, other spelling
        },
        prune=False,
    )
    assert merged == {"greenhouse": ["mine", "new"], "ashby": ["Acme"]}
    assert report.added == {"greenhouse": ["new"]}


def test_merge_prunes_dead_existing_only_when_asked() -> None:
    existing = {"lever": ["alive", "dead1"]}
    verdicts = {"lever": {"alive": "ok", "dead1": "dead"}}  # type: ignore[dict-item]

    kept, report = merge(existing, verdicts, prune=False)  # type: ignore[arg-type]
    assert kept == {"lever": ["alive", "dead1"]}
    assert report.dead_kept == {"lever": ["dead1"]}

    pruned, report = merge(existing, verdicts, prune=True)  # type: ignore[arg-type]
    assert pruned == {"lever": ["alive"]}
    assert report.pruned == {"lever": ["dead1"]}


def test_merge_keeps_unreachable_existing_boards_even_when_pruning() -> None:
    merged, _ = merge({"lever": ["slow"]}, {"lever": {"slow": "unreachable"}}, prune=True)
    assert merged == {"lever": ["slow"]}


def test_render_round_trips_through_load_plan_and_keeps_the_header(tmp_path: Path) -> None:
    path = tmp_path / "sources.yml"
    path.write_text(
        "# my notes\n#\n# more notes\n\nversion: old\nsources:\n  lever:\n    - acme\n",
        encoding="utf-8",
    )
    header, existing = read_sources(path)
    assert header.startswith("# my notes") and "more notes" in header
    assert existing == {"lever": ["acme"]}

    path.write_text(
        render_sources(header, "2026-11-26", {"greenhouse": ["b", "a"], "lever": ["acme"]}),
        encoding="utf-8",
    )
    text = path.read_text(encoding="utf-8")
    assert text.startswith("# my notes")
    assert "version: '2026-11-26'" in text  # quoted, so YAML doesn't read a date
    assert load_plan(path) == {"greenhouse": ["b", "a"], "lever": ["acme"]}


@respx.mock
async def test_run_dry_run_writes_nothing(tmp_path: Path) -> None:
    path = tmp_path / "sources.yml"
    original = "version: x\nsources:\n  lever:\n    - acme\n"
    path.write_text(original, encoding="utf-8")
    extra = tmp_path / "urls.txt"
    extra.write_text("https://jobs.lever.co/newco/1\n", encoding="utf-8")
    respx.get("https://api.lever.co/v0/postings/newco").mock(
        return_value=httpx.Response(200, json=[])
    )

    code = await run(
        sources_path=path,
        lists=[],
        extra_files=[extra],
        version="v2",
        prune=False,
        dry_run=True,
    )
    assert code == 0
    assert path.read_text(encoding="utf-8") == original

    await run(
        sources_path=path, lists=[], extra_files=[extra], version="v2", prune=False, dry_run=False
    )
    assert load_plan(path) == {"lever": ["acme", "newco"]}


def test_hn_thread_ids_keeps_only_who_is_hiring_newest_first() -> None:
    search = {
        "hits": [
            {"objectID": "3", "title": "Ask HN: Who is hiring? (December 2026)"},
            {"objectID": "2", "title": "Ask HN: Who wants to be hired? (December 2026)"},
            {"objectID": "1", "title": "Ask HN: Who is hiring? (November 2026)"},
            {"objectID": "0", "title": "Ask HN: Who is hiring? (October 2026)"},
        ]
    }
    assert hn_thread_ids(search, 2) == ["3", "1"]
    assert hn_thread_ids({}, 2) == []


def test_urls_from_hn_item_reads_escaped_links_and_bare_urls_in_top_level_posts() -> None:
    item = {
        "children": [
            {
                "text": 'Acme | SWE | NYC<p>Apply: <a href="https:&#x2F;&#x2F;jobs.ashbyhq.com'
                '&#x2F;acme" rel="nofollow">https:&#x2F;&#x2F;jobs.ashbyhq.com&#x2F;acme</a>'
            },
            {"text": "Zeta | ML | Remote (US)<p>https://jobs.lever.co/zeta/abc."},
            {"text": None},
        ]
    }
    urls = urls_from_hn_item(item)
    assert extract_boards(urls) == {
        "greenhouse": [],
        "lever": ["zeta"],
        "ashby": ["acme"],
        "workday": [],
    }


@respx.mock
async def test_gather_candidates_reads_hn_threads() -> None:
    respx.get("https://hn.algolia.com/api/v1/search_by_date").mock(
        return_value=httpx.Response(
            200, json={"hits": [{"objectID": "7", "title": "Ask HN: Who is hiring? (May)"}]}
        )
    )
    respx.get("https://hn.algolia.com/api/v1/items/7").mock(
        return_value=httpx.Response(
            200, json={"children": [{"text": "https://boards.greenhouse.io/acme/jobs/1"}]}
        )
    )
    urls = await gather_candidates([], [], hn_threads=1)
    assert urls == ["https://boards.greenhouse.io/acme/jobs/1"]


@respx.mock
async def test_gather_candidates_survives_hn_being_down() -> None:
    respx.get("https://hn.algolia.com/api/v1/search_by_date").mock(return_value=httpx.Response(503))
    assert await gather_candidates([], [], hn_threads=1) == []

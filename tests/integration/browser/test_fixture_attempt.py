"""Roadmap 3.1's bar: an attempt on a saved fixture form, in a real Chrome, is fully logged.

A headless Chrome with a throwaway profile on a free port, driven by Playwright over CDP;
the form is `tests/fixtures/forms/greenhouse_like.html`; the job and everything typed are made
up. Skipped when Google Chrome isn't installed.
"""

from __future__ import annotations

import json
import socket
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from app.applying import AttemptStatus, FieldKind, PlanField
from app.browser import ChromeLauncher, PlaywrightBrowser, find_chrome
from app.models import ApplyAttempt
from app.services.apply import ApplyService
from tests.integration.conftest import SessionFactory
from tests.integration.services.test_review_service import _job

pytestmark = pytest.mark.browser

FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "forms" / "greenhouse_like.html"
SECRETS = ("ada.example.secret@mail.test", "Lovelace-Fixture", "555 010 7777", "Because robots.")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def chrome(tmp_path: Path) -> Iterator[ChromeLauncher]:
    if find_chrome() is None:
        pytest.skip("Google Chrome isn't installed")
    launcher = ChromeLauncher(tmp_path / "profile", port=_free_port(), headless=True)
    process = launcher.start()
    try:
        yield launcher
    finally:
        if process is not None:
            process.terminate()
            process.wait(timeout=10)


def _f(key: str, selector: str, value: str, kind: FieldKind = "text") -> PlanField:
    return PlanField(key, key, selector, kind, f"profile:{key}", value)


def test_an_attempt_on_the_saved_fixture_form_is_fully_logged(
    db_session: Session, session_factory: SessionFactory, chrome: ChromeLauncher, tmp_path: Path
) -> None:
    resume = tmp_path / "sde.pdf"
    resume.write_bytes(b"%PDF-1.4 made up")
    plan = [
        _f("first_name", "#first_name", "Ada"),
        _f("last_name", "#last_name", SECRETS[1]),
        _f("email", "#email", SECRETS[0]),
        _f("phone", "#phone", SECRETS[2]),
        _f("resume", "#resume", str(resume), "file"),
        _f("source", "#source", "Employee referral", "select"),
        _f("q_why", "#question_why", SECRETS[3] + "\nSecond line.", "textarea"),
        _f("sponsorship", "#sponsorship", "true", "checkbox"),
    ]
    job = _job(db_session, fit=90, age_days=0)
    private = tmp_path / "private"
    with PlaywrightBrowser.connect(chrome.endpoint) as browser:
        result = ApplyService(
            lambda: browser, private_dir=private, session_factory=session_factory
        ).run(job, ats="fixture", url=FIXTURE.as_uri(), plan=plan, resume_key="sde")

    # every field was written into the real page and read back right
    assert result.error is None
    assert [(a.key, a.written, a.verified) for a in result.fields] == [
        (p.key, True, True) for p in plan
    ], [a.as_dict() for a in result.fields]
    assert result.status is AttemptStatus.FILLED

    # the attempt is in the database: statuses, the audit, the screenshots - and no values
    row = db_session.get(ApplyAttempt, result.id, populate_existing=True)
    assert row is not None and row.status == "filled" and row.url == FIXTURE.as_uri()
    assert [f["key"] for f in row.fields] == [p.key for p in plan]
    assert {f["kind"] for f in row.fields} == {"text", "file", "select", "textarea", "checkbox"}
    logged = json.dumps(row.fields) + str(row.error)
    assert not [secret for secret in SECRETS if secret in logged]

    # two real screenshots, under the private folder
    assert len(row.screenshots) == 2
    for name in row.screenshots:
        png = (private / name).read_bytes()
        assert png.startswith(b"\x89PNG") and len(png) > 5_000


def test_the_page_adapter_handles_values_missing_elements_and_a_dead_port(
    chrome: ChromeLauncher, tmp_path: Path
) -> None:
    with PlaywrightBrowser.connect(chrome.endpoint) as browser:
        page = browser.new_page()
        try:
            page.goto(FIXTURE.as_uri())
            # a select can be chosen by the option's value as well as by what it shows
            by_value = _f("source", "#source", "referral", "select")
            page.fill(by_value)
            assert page.read_back(by_value) == "Employee referral"
            # a checkbox goes both ways
            box = _f("box", "#sponsorship", "true", "checkbox")
            page.fill(box)
            assert page.read_back(box) == "true"
            page.fill(_f("box", "#sponsorship", "false", "checkbox"))
            assert page.read_back(box) == "false"
            # nothing attached yet: no file name; an element that isn't there reads back None
            assert page.read_back(_f("resume", "#resume", "/x/sde.pdf", "file")) is None
            assert page.read_back(_f("ghost", "#nope", "x")) is None
            shot = tmp_path / "deep" / "shot.png"
            page.screenshot(shot)
            assert shot.stat().st_size > 1_000
        finally:
            page.close()
    with pytest.raises(Exception):  # noqa: B017 - Playwright's own error type
        PlaywrightBrowser.connect(f"http://127.0.0.1:{_free_port()}")

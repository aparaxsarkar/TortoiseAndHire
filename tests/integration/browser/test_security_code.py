"""The emailed security code in a real Chrome (roadmap 3.6): a made-up page that asks for an
8-character code after Submit, and a made-up Gmail-shaped inbox that holds it."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from app.applying import MailRow, MailUnavailable, PlanField
from app.applying.mail import extract_code
from app.browser import ChromeLauncher, PlaywrightBrowser
from app.browser.fixture_server import FixtureServer
from app.browser.gmail import GmailMailbox
from app.services.apply import ApplyJob, ApplyService
from tests.integration.browser.test_fixture_attempt import chrome as chrome  # noqa: F401
from tests.integration.conftest import SessionFactory
from tests.integration.services.test_review_service import _job

pytestmark = pytest.mark.browser

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "forms"
PLAN = [PlanField("email", "Email", "#email", "text", "profile:email", "ada@mail.test")]


def _inbox(browser: PlaywrightBrowser, server: FixtureServer) -> GmailMailbox:
    return GmailMailbox(browser._context, home=server.url("gmail_like.html"), host="127.0.0.1")


def test_a_mailbox_with_its_own_sender_rule_lists_by_that_rule(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    with FixtureServer(FIXTURES) as server, PlaywrightBrowser.connect(chrome.endpoint) as browser:
        inbox = GmailMailbox(
            browser._context,
            home=server.url("gmail_like.html"),
            host="127.0.0.1",
            query="subject:receipt",
            accept=lambda address: address.startswith("someone@"),
        )
        assert [r.sender for r in inbox.recent()] == ["someone@example.com"]


def test_the_inbox_lists_only_the_ats_sender_and_the_code_is_read_from_its_message(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    with FixtureServer(FIXTURES) as server, PlaywrightBrowser.connect(chrome.endpoint) as browser:
        inbox = _inbox(browser, server)
        rows = inbox.recent()
        # (the sender that is not the ATS's own is dropped: two rows are left, not three)
        assert [r.sender for r in rows] == ["no-reply@us.greenhouse-mail.io"] * 2
        assert extract_code(inbox.body(rows[0]), 8) == "Qx7mP2aZ"


def _classes(browser: PlaywrightBrowser, row: str) -> list[str]:
    page = next(p for p in browser._context().pages if p.locator(f"#{row}").count())
    return (page.locator(f"#{row}").get_attribute("class") or "").split()


def test_a_message_the_worker_opens_is_marked_unread_again_unless_i_had_read_it(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    with FixtureServer(FIXTURES) as server, PlaywrightBrowser.connect(chrome.endpoint) as browser:
        inbox = _inbox(browser, server)
        unread, read_before = inbox.recent()
        assert "zE" in _classes(browser, "r0") and "yO" in _classes(browser, "r2")
        inbox.body(unread)  # opened: Gmail marks it read ...
        assert "zE" in _classes(browser, "r0") and "yO" not in _classes(browser, "r0")  # ... back
        assert "x7" not in _classes(browser, "r0")  # (and the row is not left selected)
        inbox.links(unread)  # the same through the other way a message is opened
        assert "zE" in _classes(browser, "r0")
        inbox.body(read_before)  # one I had read myself stays read
        assert "yO" in _classes(browser, "r2") and "zE" not in _classes(browser, "r2")


def test_a_browser_that_is_not_on_gmail_is_not_signed_in(
    chrome: ChromeLauncher,  # noqa: F811
) -> None:
    with FixtureServer(FIXTURES) as server, PlaywrightBrowser.connect(chrome.endpoint) as browser:
        inbox = GmailMailbox(
            browser._context, home=server.url("gmail_like.html"), host="mail.google.com"
        )
        with pytest.raises(MailUnavailable, match="not signed in"):
            inbox.recent()


def test_the_worker_types_the_emailed_code_and_submits_again(
    db_session: Session,
    session_factory: SessionFactory,
    chrome: ChromeLauncher,  # noqa: F811
    tmp_path: Path,
) -> None:
    job = _job(db_session, fit=90, age_days=0)
    with FixtureServer(FIXTURES) as server, PlaywrightBrowser.connect(chrome.endpoint) as browser:
        inbox = _inbox(browser, server)
        # the made-up inbox always holds the message, so the baseline taken before Submit is
        # told it is empty: the page's own first Submit is what makes the message "new"
        real_recent, calls = inbox.recent, {"n": 0}

        def recent() -> list[MailRow]:
            calls["n"] += 1
            return [] if calls["n"] == 1 else real_recent()

        inbox.recent = recent  # type: ignore[method-assign]
        service = ApplyService(
            lambda: browser, private_dir=tmp_path, session_factory=session_factory, mailbox=inbox
        )
        [result] = service.run_batch(
            [
                ApplyJob(
                    job, "greenhouse", server.url("submit_code_like.html"), PLAN, "sde", submit=True
                )
            ]
        )
    assert result.status.value == "submitted" and result.error is None

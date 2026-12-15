"""The Gmail tab as a `Mailbox` (roadmap 3.6, ADR-0014).

I sign in to Gmail once, in the dedicated browser; this opens (or reuses) a tab there and reads
**only mail from the ATS's own sender**: the search is by sender, rows from any other address
are dropped before anyone sees them, and `body` opens only a row this tab listed itself. Nothing
else in the mailbox is looked at, and nothing it shows is kept: the caller gets a row's sender,
subject and a key, then (for the one fresh message) its text, which it reads for the code.

Gmail has no stable public markup, so the selectors below are the ones its message list has used
for years (`tr.zA` rows, `span[email]`, `span.bog`, `div.a3s`); when they stop matching the
listing is empty and the job falls back to me - it never guesses.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any
from urllib.parse import quote, urlparse

from playwright.sync_api import BrowserContext, Page
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from app.applying.mail import SENDERS, MailRow, MailUnavailable, sender_allowed

GMAIL = "https://mail.google.com/mail/u/0/"
GMAIL_HOST = "mail.google.com"
ROW = "tr.zA"
BODY = "div.a3s"
LIST_WAIT_MS = 8_000
BODY_WAIT_MS = 8_000
MAX_ROWS = 10  # the newest few are enough: the code's email is the newest

# one row's sender address, subject, and a key: the thread id with the time Gmail shows for it,
# so a second email in the same thread is a new key
_ROWS = """rows => rows.slice(0, MAX_ROWS).map((row, i) => {
  const who = row.querySelector('span[email]');
  const subject = row.querySelector('span.bog');
  const thread = row.querySelector('[data-legacy-thread-id]');
  const when = row.querySelector('td.xW span[title]');
  return {
    index: i,
    sender: who ? (who.getAttribute('email') || '') : '',
    subject: subject ? subject.innerText : '',
    key: (thread ? thread.getAttribute('data-legacy-thread-id') : '?' + i) + '|'
         + (when ? when.getAttribute('title') : ''),
  };
})"""
_LAST_BODY = "els => els.length ? els[els.length - 1].innerText : ''"
_LAST_LINKS = (
    "els => els.length ? [...els[els.length - 1].querySelectorAll('a[href]')].map(a => a.href) : []"
)


class GmailMailbox:
    def __init__(
        self,
        context: Callable[[], BrowserContext],
        *,
        home: str = GMAIL,
        host: str = GMAIL_HOST,
        senders: Sequence[str] = SENDERS,
        newer_than: str = "1d",
        max_rows: int = MAX_ROWS,
    ) -> None:
        self._max_rows = max_rows
        self._context = context
        self._senders = tuple(senders)  # the only addresses this mailbox lists or opens
        self._query = "from:(" + " OR ".join(self._senders) + f") newer_than:{newer_than}"
        self._home = home  # (tests point these at a made-up Gmail-shaped page)
        self._host = host
        self._page: Page | None = None
        self._listed: dict[str, int] = {}  # key -> the row's place in the list, from `recent`

    def _tab(self) -> Page:
        if self._page is not None and not self._page.is_closed():
            return self._page
        context = self._context()
        for page in context.pages:
            if urlparse(page.url).hostname == self._host:
                self._page = page
                return page
        self._page = context.new_page()
        return self._page

    def recent(self) -> list[MailRow]:
        page = self._tab()
        try:
            page.goto(self._home + "#search/" + quote(self._query))
            page.reload()  # a search shown before is not refreshed by going to it again
            if urlparse(page.url).hostname != self._host:
                raise MailUnavailable("the dedicated browser is not signed in to Gmail")
            try:
                page.wait_for_selector(ROW, timeout=LIST_WAIT_MS)
            except PlaywrightTimeout:
                self._listed = {}
                return []  # nothing from that sender (or Gmail's markup moved: the same to me)
            found: list[dict[str, Any]] = page.locator(ROW).evaluate_all(
                _ROWS.replace("MAX_ROWS", str(self._max_rows))
            )
        except MailUnavailable:
            raise
        except Exception as exc:
            raise MailUnavailable(f"Gmail could not be read ({type(exc).__name__})") from exc
        rows = [
            MailRow(str(f["key"]), str(f["sender"]), str(f["subject"]))
            for f in found
            if sender_allowed(str(f["sender"]), self._senders)  # any other sender is dropped here
        ]
        self._listed = {
            str(f["key"]): int(f["index"])
            for f in found
            if sender_allowed(f["sender"], self._senders)
        }
        return rows

    def body(self, row: MailRow) -> str:
        index = self._listed.get(row.key)
        if index is None or not sender_allowed(row.sender, self._senders):
            raise MailUnavailable("not a message this tab listed")
        page = self._tab()
        try:
            page.locator(ROW).nth(index).locator("span.bog").click()
            page.wait_for_selector(BODY, timeout=BODY_WAIT_MS)
            text = page.locator(BODY).evaluate_all(_LAST_BODY)
        except Exception as exc:
            raise MailUnavailable(
                f"the message could not be opened ({type(exc).__name__})"
            ) from exc
        return str(text)

    def links(self, row: MailRow) -> list[str]:
        index = self._listed.get(row.key)
        if index is None or not sender_allowed(row.sender, self._senders):
            raise MailUnavailable("not a message this tab listed")
        page = self._tab()
        try:
            page.locator(ROW).nth(index).locator("span.bog").click()
            page.wait_for_selector(BODY, timeout=BODY_WAIT_MS)
            found = page.locator(BODY).evaluate_all(_LAST_LINKS)
        except Exception as exc:
            raise MailUnavailable(
                f"the message could not be opened ({type(exc).__name__})"
            ) from exc
        return [str(link) for link in found]

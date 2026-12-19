"""A fake browser for the apply worker's tests: pages are dicts, failures are switches."""

from __future__ import annotations

from collections.abc import Collection
from pathlib import Path

from app.applying import FrameInfo, MailRow, MailUnavailable, PageSignals, PlanField
from app.applying.types import LiveQuestion


class FakePage:
    def __init__(
        self,
        *,
        missing: set[str] | None = None,
        mangled: dict[str, str] | None = None,
        no_readback: set[str] | None = None,
        broken_goto: bool = False,
        blocked: str | None = None,
        blocked_after_fill: str | None = None,
        confirms: bool = False,
        code_step: bool = False,
        text: str | None = None,
        url: str | None = None,
        untagged: bool = False,
    ) -> None:
        self.url = url or "https://boards.example/job"
        self.untagged = untagged  # a Workday tab that forgot its name after Submit
        self.page_text = text  # what the page says instead of a form ("Job not found")
        self.values: dict[str, str] = {}
        self.missing = missing or set()  # selectors that aren't on the page: fill raises
        self.mangled = mangled or {}  # selector -> what the page reads back instead
        self.no_readback = no_readback or set()  # selectors whose element vanishes after filling
        self.broken_goto = broken_goto
        self.visited: list[str] = []
        self.closed = False
        # a human check: the URL of the frame that is showing (None: nothing to solve). It
        # shows from the start (`blocked`) or appears once the form has been filled.
        self.blocked = blocked
        self.blocked_after_fill = blocked_after_fill
        self.in_front = 0
        self.required_empty: list[str] = []  # names the page says are still required and empty
        self.reload_on_solve = False  # solving reloads the page: the form comes back empty
        self.tag = ""  # the name `mark` gave this tab
        self.submitted = 0  # how many times Submit was pressed
        self.confirms = confirms  # once Submit is pressed the page says the application is in
        self.code_step = code_step  # ... but first asks for an emailed code (until `solve`)
        self.broken_submit = False
        # Greenhouse's emailed code: once Submit is pressed `code_length` boxes show until the
        # right `code_is` is typed and Submit pressed again
        self.code_length = 0
        self.code_is = ""
        self.typed: list[str] = []
        self.code_entered = False

    def goto(self, url: str) -> None:
        if self.broken_goto:
            raise ConnectionError("net::ERR_NAME_NOT_RESOLVED")
        self.visited.append(url)

    def fill(self, plan: PlanField) -> None:
        if plan.selector in self.missing:
            raise LookupError(f"no element {plan.selector}")
        self.values[plan.selector] = plan.value
        if self.blocked_after_fill is not None:
            self.blocked, self.blocked_after_fill = self.blocked_after_fill, None

    def present(self, plan: PlanField) -> bool:
        return plan.selector not in self.missing

    def wait(self, seconds: float) -> None:
        self.waited = getattr(self, "waited", 0.0) + seconds

    def empty_required(self) -> list[str]:
        return list(self.required_empty)

    def new_questions(self, known: Collection[str]) -> list[LiveQuestion]:
        shown = [q for q in getattr(self, "live", []) if q.key not in known]
        return shown if self.values else []  # (they appear once something has been answered)

    def signals(self) -> PageSignals:
        frames = (FrameInfo(self.blocked, True),) if self.blocked else ()
        text = self.page_text or "Apply for this job"
        if self.submitted and self.code_step:
            text = "Enter the security code we emailed you"
        elif self.code_boxes():
            text = "Enter the 8-character code to confirm you're a human"
        elif self.submitted and self.confirms:
            text = "Thank you for applying. We have received your application."
        return PageSignals(self.url, "Apply", text, frames)

    def code_boxes(self) -> int:
        shown = self.submitted > 0 and self.code_length > 0 and not self.code_entered
        return self.code_length if shown else 0

    def enter_code(self, code: str) -> bool:
        self.typed.append(code)
        return len(code) == self.code_boxes()

    def mark(self, tag: str) -> None:
        self.tag = tag

    def submit(self) -> None:
        if self.broken_submit:
            raise LookupError("0 submit buttons")
        self.submitted += 1
        if self.code_length and self.typed and self.typed[-1] == self.code_is:
            self.code_entered = True  # the right code, then Submit again: the page lets it through

    def bring_to_front(self) -> None:
        self.in_front += 1

    def solve(self) -> None:
        """What I do in the tab: the check goes away."""
        self.blocked = None
        self.code_step = False
        if self.reload_on_solve:
            self.values.clear()

    def read_back(self, plan: PlanField) -> str | None:
        if plan.selector in self.no_readback:
            return None
        return self.mangled.get(plan.selector, self.values.get(plan.selector))

    def screenshot(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\x89PNG fake")

    def close(self) -> None:
        self.closed = True


class FakeBrowser:
    """Hands out its pages one per `new_page` (the last one again if asked for more)."""

    def __init__(
        self,
        page: FakePage | None = None,
        *,
        broken: bool = False,
        pages: list[FakePage] | None = None,
    ) -> None:
        self.pages = pages or [page or FakePage()]
        self.page = self.pages[0]
        self.broken = broken
        self.opened = 0

    def tabs(self) -> list[tuple[str, FakePage]]:
        if self.broken:
            raise ConnectionError("Chrome isn't running")
        return [(p.tag, p) for p in self.pages if p.tag and not p.closed]  # (a closed tab is gone)

    def untagged_tabs(self) -> list[FakePage]:
        if self.broken:
            raise ConnectionError("Chrome isn't running")
        return [p for p in self.pages if p.untagged and not p.closed]

    def new_page(self) -> FakePage:
        if self.broken:
            raise ConnectionError("Chrome isn't running")
        page = self.pages[min(self.opened, len(self.pages) - 1)]
        self.opened += 1
        return page


class FakeMailbox:
    """A mailbox with some old mail and, once the page's Submit has been pressed, new mail."""

    def __init__(
        self,
        page: FakePage,
        *,
        old: list[tuple[MailRow, str]] | None = None,
        new: list[tuple[MailRow, str]] | None = None,
        broken: bool = False,
    ) -> None:
        self.page = page
        self.old = old or []
        self.new = new or []
        self.broken = broken
        self.opened: list[str] = []  # the keys of the messages whose text was read

    def _all(self) -> list[tuple[MailRow, str]]:
        return [*(self.new if self.page.submitted else []), *self.old]

    def recent(self) -> list[MailRow]:
        if self.broken:
            raise MailUnavailable("not signed in")
        return [row for row, _ in self._all()]

    def body(self, row: MailRow) -> str:
        self.opened.append(row.key)
        return {r.key: text for r, text in self._all()}[row.key]

    def links(self, row: MailRow) -> list[str]:
        """The links of a message: those written in its text (a fake has no real anchors)."""
        self.opened.append(row.key)
        text = {r.key: t for r, t in self._all()}[row.key]
        return [word for word in text.split() if word.startswith("https://")]


class FakeNotifier:
    def __init__(self, *, broken: bool = False) -> None:
        self.sent: list[tuple[str, str]] = []
        self.broken = broken

    def notify(self, title: str, message: str) -> None:
        if self.broken:
            raise OSError("no osascript")
        self.sent.append((title, message))

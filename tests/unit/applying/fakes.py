"""A fake browser for the apply worker's tests: pages are dicts, failures are switches."""

from __future__ import annotations

from pathlib import Path

from app.applying import PlanField


class FakePage:
    def __init__(
        self,
        *,
        missing: set[str] | None = None,
        mangled: dict[str, str] | None = None,
        no_readback: set[str] | None = None,
        broken_goto: bool = False,
    ) -> None:
        self.values: dict[str, str] = {}
        self.missing = missing or set()  # selectors that aren't on the page: fill raises
        self.mangled = mangled or {}  # selector -> what the page reads back instead
        self.no_readback = no_readback or set()  # selectors whose element vanishes after filling
        self.broken_goto = broken_goto
        self.visited: list[str] = []
        self.closed = False

    def goto(self, url: str) -> None:
        if self.broken_goto:
            raise ConnectionError("net::ERR_NAME_NOT_RESOLVED")
        self.visited.append(url)

    def fill(self, plan: PlanField) -> None:
        if plan.selector in self.missing:
            raise LookupError(f"no element {plan.selector}")
        self.values[plan.selector] = plan.value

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
    def __init__(self, page: FakePage | None = None, *, broken: bool = False) -> None:
        self.page = page or FakePage()
        self.broken = broken
        self.opened = 0

    def new_page(self) -> FakePage:
        if self.broken:
            raise ConnectionError("Chrome isn't running")
        self.opened += 1
        return self.page

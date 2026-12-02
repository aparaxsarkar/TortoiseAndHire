"""Playwright attached to the dedicated Chrome: the `Browser` and `FormPage` ports (roadmap 3.1).

`PlaywrightBrowser.connect(endpoint)` attaches to a Chrome that is already running
(`ChromeLauncher`), over CDP - it does not start or own it, and `close()` only detaches.
One tab per job (`new_page`), opened in the profile's own context so its sign-ins apply.
Values are written the way a person would (typing, choosing, ticking, attaching) and read
back from the element, so `verify` checks what the page really holds.
"""

from __future__ import annotations

from pathlib import Path
from types import TracebackType
from typing import Self

from playwright.sync_api import Browser as PlaywrightBrowserHandle
from playwright.sync_api import Page, Playwright, sync_playwright

from app.applying.types import PlanField

TIMEOUT_MS = 8_000


class PlaywrightFormPage:
    def __init__(self, page: Page) -> None:
        self._page = page
        page.set_default_timeout(TIMEOUT_MS)

    def goto(self, url: str) -> None:
        self._page.goto(url, wait_until="load")

    def fill(self, plan: PlanField) -> None:
        loc = self._page.locator(plan.selector).first
        if plan.kind in ("text", "textarea"):
            loc.fill(plan.value)
        elif plan.kind == "select":
            try:
                loc.select_option(label=plan.value)
            except Exception:  # not a visible label: try the option's value
                loc.select_option(value=plan.value)
        elif plan.kind == "checkbox":
            loc.set_checked(plan.value.lower() == "true")
        else:  # file
            loc.set_input_files(plan.value)

    def read_back(self, plan: PlanField) -> str | None:
        loc = self._page.locator(plan.selector).first
        if loc.count() == 0:
            return None
        if plan.kind in ("text", "textarea"):
            return loc.input_value()
        if plan.kind == "select":
            return str(loc.evaluate("el => el.options[el.selectedIndex]?.text ?? ''"))
        if plan.kind == "checkbox":
            return "true" if loc.is_checked() else "false"
        name = loc.evaluate("el => el.files && el.files[0] ? el.files[0].name : ''")
        return str(name) if name else None

    def screenshot(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._page.screenshot(path=str(path), full_page=True)

    def close(self) -> None:
        self._page.close()


class PlaywrightBrowser:
    def __init__(self, playwright: Playwright, browser: PlaywrightBrowserHandle) -> None:
        self._playwright = playwright
        self._browser = browser

    @classmethod
    def connect(cls, endpoint: str) -> Self:
        playwright = sync_playwright().start()
        try:
            return cls(playwright, playwright.chromium.connect_over_cdp(endpoint))
        except Exception:
            playwright.stop()
            raise

    def new_page(self) -> PlaywrightFormPage:
        context = (
            self._browser.contexts[0] if self._browser.contexts else self._browser.new_context()
        )
        return PlaywrightFormPage(context.new_page())

    def close(self) -> None:
        """Detach; Chrome itself keeps running."""
        self._browser.close()
        self._playwright.stop()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

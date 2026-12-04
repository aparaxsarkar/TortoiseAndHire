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
from urllib.parse import urlparse

from playwright.sync_api import Browser as PlaywrightBrowserHandle
from playwright.sync_api import Frame, Locator, Page, Playwright, sync_playwright

from app.applying.challenge import FrameInfo, PageSignals
from app.applying.types import PlanField
from app.browser.window import raise_chrome

TIMEOUT_MS = 8_000
TEXT_CHARS = 4_000  # how much of the page's text `signals` reads

# is the element - and every ancestor - opaque? (Playwright's is_visible() counts opacity 0 as
# visible; an invisible reCAPTCHA's challenge frame is hidden that way.)
# the names of the form's required controls that hold nothing (a radio / checkbox group counts
# as done when one of its boxes is ticked)
_EMPTY_REQUIRED = """() => {
  const seen = new Set(), empty = [];
  for (const el of document.querySelectorAll('form [required]')) {
    const name = el.name || el.id; if (!name || seen.has(name)) continue; seen.add(name);
    if (el.type === 'radio' || el.type === 'checkbox') {
      const group = document.querySelectorAll(`input[name="${CSS.escape(name)}"]`);
      if (![...group].some(g => g.checked)) empty.push(name);
    } else if (el.type === 'file') { if (!(el.files && el.files.length)) empty.push(name); }
    else if (!el.value || !el.value.trim()) empty.push(name);
  }
  return empty;
}"""

_OPAQUE = """el => { for (let n = el; n; n = n.parentElement) {
  if (parseFloat(getComputedStyle(n).opacity) === 0) return false } return true }"""


def _on_screen(frame: Frame) -> bool:
    """Is this frame's element something a person can see: a real box, on the page, not hidden."""
    try:
        element = frame.frame_element()
        box = element.bounding_box()
        if box is None or box["width"] < 10 or box["height"] < 10:
            return False
        if box["x"] + box["width"] <= 0 or box["y"] + box["height"] <= 0:
            return False  # parked off the page
        return bool(element.is_visible() and element.evaluate(_OPAQUE))
    except Exception:  # the frame is gone or navigating: not something to wait on
        return False


class PlaywrightFormPage:
    def __init__(self, page: Page, port: int | None = None) -> None:
        self._page = page
        self._port = port  # the debugging port of the Chrome this tab lives in
        page.set_default_timeout(TIMEOUT_MS)

    def goto(self, url: str) -> None:
        self._page.goto(url, wait_until="load")

    def wait(self, seconds: float) -> None:
        self._page.wait_for_timeout(int(seconds * 1000))

    def empty_required(self) -> list[str]:
        return [str(n) for n in self._page.evaluate(_EMPTY_REQUIRED)]

    def _boxes(self, plan: PlanField) -> Locator:
        return self._page.locator(plan.selector)

    def _choose(self, plan: PlanField) -> None:
        """One option of a dropdown or of a radio group, by what it says."""
        group = self._boxes(plan)
        if group.first.evaluate("el => el.tagName") == "SELECT":
            try:
                group.first.select_option(label=plan.value)
            except Exception:  # not a visible label: try the option's value
                group.first.select_option(value=plan.value)
            return
        for i in range(group.count()):
            box = group.nth(i)
            if box.get_attribute("value") == plan.value:
                box.check()
                return
        raise LookupError("no such option")

    def _tick(self, plan: PlanField) -> None:
        """Exactly the wanted boxes of a checkbox group ticked, the others not."""
        wanted = {v for v in plan.value.split("\n") if v.strip()}
        group = self._boxes(plan)
        found = set()
        for i in range(group.count()):
            box = group.nth(i)
            value = box.get_attribute("value") or ""
            box.set_checked(value in wanted)
            if value in wanted:
                found.add(value)
        if found != wanted:
            raise LookupError("no such option")

    def _autocomplete(self, plan: PlanField) -> None:
        """Type like a person (key presses start the box's search), then pick the suggestion
        that names the place; a box that offers nothing is a failure, not a guess."""
        box = self._page.locator(plan.selector).first
        box.click()
        box.fill("")
        box.press_sequentially(plan.value, delay=60)
        items = self._page.locator(plan.suggestions)
        items.first.wait_for(state="visible", timeout=TIMEOUT_MS)
        place = plan.value.split(",")[0].strip().lower()
        texts = items.all_inner_texts()
        wanted = next((i for i, t in enumerate(texts) if t.strip().lower().startswith(place)), 0)
        items.nth(wanted).click()

    def fill(self, plan: PlanField) -> None:
        if plan.kind == "autocomplete":
            return self._autocomplete(plan)
        if plan.kind == "choice":
            return self._choose(plan)
        if plan.kind == "choices":
            return self._tick(plan)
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
        if plan.kind in ("choice", "choices"):
            return self._read_choice(plan)
        loc = self._page.locator(plan.selector).first
        if loc.count() == 0:
            return None
        if plan.kind in ("text", "textarea", "autocomplete"):
            return loc.input_value()
        if plan.kind == "select":
            return str(loc.evaluate("el => el.options[el.selectedIndex]?.text ?? ''"))
        if plan.kind == "checkbox":
            return "true" if loc.is_checked() else "false"
        name = loc.evaluate("el => el.files && el.files[0] ? el.files[0].name : ''")
        return str(name) if name else None

    def _read_choice(self, plan: PlanField) -> str | None:
        group = self._boxes(plan)
        if group.count() == 0:
            return None
        if group.first.evaluate("el => el.tagName") == "SELECT":
            text = group.first.evaluate("el => el.options[el.selectedIndex]?.text ?? ''")
            return str(text)
        ticked = [
            group.nth(i).get_attribute("value") or ""
            for i in range(group.count())
            if group.nth(i).is_checked()
        ]
        if plan.kind == "choice":
            return ticked[0] if ticked else None
        return "\n".join(ticked)

    def signals(self) -> PageSignals:
        """The title, the start of the visible text and every frame with whether it is on
        screen - what `app.applying.detect` needs. Only looks; nothing is clicked."""
        text = self._page.evaluate("n => (document.body?.innerText ?? '').slice(0, n)", TEXT_CHARS)
        frames = tuple(
            FrameInfo(frame.url, _on_screen(frame))
            for frame in self._page.frames
            if frame != self._page.main_frame
        )
        return PageSignals(self._page.url, self._page.title(), str(text), frames)

    def bring_to_front(self) -> None:
        """Select this tab and lift Chrome's window above whatever else is open."""
        self._page.bring_to_front()
        if self._port is not None:
            raise_chrome(self._port)

    def screenshot(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._page.screenshot(path=str(path), full_page=True)

    def close(self) -> None:
        self._page.close()


class PlaywrightBrowser:
    def __init__(
        self,
        playwright: Playwright,
        browser: PlaywrightBrowserHandle,
        port: int | None = None,
    ) -> None:
        self._playwright = playwright
        self._browser = browser
        self._port = port

    @classmethod
    def connect(cls, endpoint: str) -> Self:
        playwright = sync_playwright().start()
        try:
            return cls(
                playwright,
                playwright.chromium.connect_over_cdp(endpoint),
                urlparse(endpoint).port,
            )
        except Exception:
            playwright.stop()
            raise

    def new_page(self) -> PlaywrightFormPage:
        context = (
            self._browser.contexts[0] if self._browser.contexts else self._browser.new_context()
        )
        return PlaywrightFormPage(context.new_page(), self._port)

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

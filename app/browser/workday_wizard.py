"""The signed-in Workday application wizard in a tab (roadmap 3.8c).

Written from what a real tenant's My Information step showed (2026-12-06, read before typing):
every question is a `formField-<key>` block with one control inside - a text box, radios, a
button that opens a list (`aria-haspopup=listbox`, the options are `li[role=option]`), a search
box that opens a list of `promptOption`s (`data-uxi-widget-type=selectinput`), a tick box. The
footer's "Save and Continue" (`pageFooterNextButton`) sits under the same kind of overlay as the
sign-in buttons and is pressed the same way. Nothing here presses Submit.
"""

from __future__ import annotations

import re
import time

from app.applying.workday import WdField
from app.browser.playwright_browser import pick_option
from app.browser.workday import PlaywrightWorkdaySession

# (only the open list's options: closed ones from earlier answers stay in the page, hidden)
_DROPDOWN = (
    "ul[role=listbox]:not([data-automation-id=selectedItemList]) li[role=option] >> visible=true"
)
_PROMPT = '[data-automation-id="activeListContainer"] [data-automation-id="promptOption"]'
MAX_DEPTH = 4  # levels of a tree list to go down
# where a posting is seen, best branch first
_BRANCHES = (r"job|board", r"social|online|internet", r"web|career|site")


def _branch(names: list[str]) -> int | None:
    for pattern in _BRANCHES:
        for i, name in enumerate(names):
            if re.search(pattern, name.lower()):
                return i
    return None


SHORT_LIST = 12  # a list this short is all on screen: no need to type to find an option
OPEN_TRIES = 3
OPEN_WAIT = 2.5  # seconds more for a list that has not shown its options yet
UPLOAD_WAIT = 8.0  # seconds after a file is attached: Workday reads it and fills from it
LIST_WAIT = 1.2  # seconds for a list to open or to filter
MOVE_WAIT = 20.0  # seconds for "Save and Continue" to land on another step
POLL = 0.5

_COMPLAINT = re.compile(r"error|required|must|invalid|please|enter|select|missing", re.I)
_STEP_NAME = re.compile(r"current step \d+ of \d+\s*(.*)", re.S | re.I)

_FIELDS = """() => [...document.querySelectorAll('[data-automation-id^="formField-"]')].map(f => {
  const key = f.getAttribute('data-automation-id').slice('formField-'.length);
  const raw = (f.querySelector('label, legend') || {innerText: ''}).innerText;
  const radios = [...f.querySelectorAll('input[type=radio]')];
  const btn = f.querySelector('button[aria-haspopup=listbox]');
  const search = f.querySelector('input[data-uxi-widget-type=selectinput]');
  const ticks = [...f.querySelectorAll('input[type=checkbox]')];
  const box = ticks.length === 1 ? ticks[0] : null;
  const area = f.querySelector('textarea');
  const file = f.querySelector('input[type=file]');
  const text = f.querySelector('input[type=text], input:not([type])');
  const picked = [...f.querySelectorAll('[data-automation-id=selectedItem]')]
    .map(e => e.innerText.trim().replace(/\\s+/g, ' '));
  let control = 'other', element = '', options = [], value = '';
  const name = r => ((r.labels && r.labels[0]) ? r.labels[0].innerText : r.value).trim();
  const part = k => f.querySelector('[data-automation-id="dateSection' + k + '-input"]');
  const month = part('Month');
  if (month) {
    control = 'date'; element = f.getAttribute('data-automation-id');
    const v = [part('Month'), part('Day'), part('Year')].map(i => (i ? i.value : ''));
    const two = x => (x.length === 1 ? '0' + x : x);
    value = v.every(x => x) ? [two(v[0]), two(v[1]), v[2]].join('/') : '';
  } else if (radios.length) {
    control = 'radio'; element = radios[0].name || radios[0].id;
    options = radios.map(name); const on = radios.find(r => r.checked); value = on ? name(on) : '';
  } else if (btn) {
    control = 'dropdown'; element = btn.id;
    const t = btn.innerText.trim(); value = /^select one$/i.test(t) ? '' : t;
  } else if (search) {
    control = 'search'; element = search.id; value = picked.join('\\n');
  } else if (ticks.length > 1) {
    control = 'checks'; element = f.getAttribute('data-automation-id');
    options = ticks.map(name); value = ticks.filter(t => t.checked).map(name).join('\\n');
  } else if (box) {
    control = 'checkbox'; element = box.id; value = box.checked ? 'true' : 'false';
  } else if (area) {
    control = 'textarea'; element = area.id; value = area.value;
  } else if (file) {
    control = 'file'; element = file.id;
  } else if (text) {
    control = 'text'; element = text.id; value = text.value;
  }
  return {key, label: raw.replace(/\\*/g, '').replace(/\\s+/g, ' ').trim(),
          required: raw.includes('*'), control, element, options, value};
}).filter(f => f.key).concat([...document.querySelectorAll(
  '[data-automation-id="attachments-FileUpload"]')].map(box => {
    const id = box.getAttribute('aria-labelledby');
    const raw = ((id && document.getElementById(id)) || {innerText: 'Attachment'}).innerText;
    const items = box.parentElement.querySelectorAll('[data-automation-id^="file-upload-item"]');
    const names = [...items].map(e => e.innerText.trim().split('\\n')[0].trim()).join('\\n');
    return {key: 'attachments', label: raw.replace(/\\*/g, '').trim(), required: raw.includes('*'),
            control: 'file', element: '', options: [], value: names};
  }))"""


class PlaywrightWorkdayWizard(PlaywrightWorkdaySession):
    # -- looking -------------------------------------------------------------------------

    def step(self) -> str:
        text = self._page.locator('[data-automation-id="progressBarActiveStep"]').first
        try:
            found = _STEP_NAME.search(text.inner_text())
        except Exception:
            return ""
        return " ".join(found.group(1).split()) if found else ""

    def fields(self) -> list[WdField]:
        found = self._page.evaluate(_FIELDS)
        return [
            WdField(
                f["key"],
                f["label"],
                bool(f["required"]),
                f["control"],
                f["element"],
                tuple(f["options"]),
                f["value"],
            )
            for f in found
        ]

    def _control(self, item: WdField):  # type: ignore[no-untyped-def]
        return self._page.locator(f'[id="{item.element}"]').first

    def _close_lists(self) -> None:
        self._page.keyboard.press("Escape")
        time.sleep(0.3)

    def options(self, item: WdField) -> tuple[str, ...]:
        if item.control == "radio":
            return item.options
        if item.control not in ("dropdown", "search"):
            return ()
        self._open(item)
        names = self._offered(item)
        self._close_lists()
        return tuple(names)

    def _open(self, item: WdField) -> None:
        """Open the control's list. A click that lands while the last list is still closing
        toggles it shut: look for the options, and click again if there are none."""
        ctl = self._control(item)
        for _ in range(OPEN_TRIES):
            self._close_lists()
            # (the middle of the screen: the sticky footer covers the bottom edge, and a click
            # that lands on it opens nothing)
            ctl.evaluate("el => el.scrollIntoView({block: 'center'})")
            time.sleep(0.3)
            ctl.click(force=True)
            time.sleep(LIST_WAIT)
            deadline = time.monotonic() + OPEN_WAIT
            while time.monotonic() < deadline:
                if self._offered(item):
                    return
                time.sleep(POLL)

    def _offered(self, item: WdField) -> list[str]:
        if item.control == "dropdown":
            texts = self._page.locator(_DROPDOWN).all_inner_texts()
            return [t.strip() for t in texts if t.strip() and t.strip().lower() != "select one"]
        texts = self._page.locator(_PROMPT).all_inner_texts()
        return [t.strip() for t in dict.fromkeys(texts) if t.strip()]

    # -- writing -------------------------------------------------------------------------

    def write(self, item: WdField, value: str) -> None:
        if item.control in ("text", "textarea"):
            self._control(item).fill(value)
        elif item.control == "radio":
            labels = self._page.locator(
                f'[data-automation-id="formField-{item.key}"] input[type=radio]'
            )
            found = pick_option(list(item.options), [value])
            if found is None:
                raise LookupError("no such option")
            labels.nth(found).check(force=True)
        elif item.control == "date":  # MM/DD/YYYY: typed into the month box, it moves on itself
            month = self._page.locator(
                f'[data-automation-id="{item.element}"] '
                '[data-automation-id="dateSectionMonth-input"]'
            ).first
            month.focus()  # (the box lies under its display text: focus, not click)
            self._page.keyboard.type(value.replace("/", ""), delay=60)
            self._page.keyboard.press("Tab")
        elif item.control == "checks":
            wanted = [v for v in value.split("\n") if v.strip()]
            chosen = {pick_option(list(item.options), [w]) for w in wanted}
            if None in chosen:
                raise LookupError("no such option")
            boxes = self._page.locator(
                f'[data-automation-id="{item.element}"] input[type=checkbox]'
            )
            for i in range(boxes.count()):
                boxes.nth(i).set_checked(i in chosen, force=True)
        elif item.control == "checkbox":
            self._control(item).set_checked(value.lower() == "true", force=True)
        elif item.control == "dropdown":
            self._open(item)
            if len(self._offered(item)) > SHORT_LIST:
                self._page.keyboard.type(value[:8], delay=40)  # (a long list shows what is typed)
                time.sleep(0.6)
            self._choose(item, _DROPDOWN, value)
        elif item.control == "search":
            self._open(item)
            self._drill(item, value)
        elif item.control == "file":
            self._page.locator(
                '[data-automation-id="file-upload-input-ref"]'
            ).first.set_input_files(value)
            time.sleep(UPLOAD_WAIT)  # (Workday reads the file and fills sections from it)
        else:
            raise LookupError("a control I don't write")

    def _selected(self, item: WdField) -> int:
        return self._page.locator(
            f'[data-automation-id="formField-{item.key}"] [data-automation-id="selectedItem"]'
        ).count()

    def _drill(self, item: WdField, value: str) -> None:
        """A search list may be a tree ("Job Sites" > "LinkedIn"): pick the wanted leaf where it
        is; otherwise go down into the branch most like a place a job is seen, and look again.
        A leaf that is not the wanted one is taken back out at once: nothing is left chosen that
        was not asked for."""
        before = self._selected(item)
        for _ in range(MAX_DEPTH):
            names = self._offered(item)
            found = pick_option(names, [value])
            if found is None:
                found = _branch(names)
            if found is None:
                break
            self._page.locator(_PROMPT).nth(found).click(force=True)
            time.sleep(LIST_WAIT)
            if self._selected(item) > before:
                if not self._holds(item, value):  # a leaf, but not mine: take it back
                    self._unselect(item)
                    raise LookupError("no such option")
                return
        self._close_lists()
        raise LookupError("no such option")

    def _holds(self, item: WdField, value: str) -> bool:
        now = next((f for f in self.fields() if f.key == item.key), None)
        names = (now.value if now else "").split("\n")
        return pick_option([n for n in names if n], [value]) is not None

    def _unselect(self, item: WdField) -> None:
        chip = self._page.locator(
            f'[data-automation-id="formField-{item.key}"] [data-automation-id="DELETE_charm"]'
        )
        for _ in range(chip.count()):
            chip.first.click(force=True)
            time.sleep(0.5)

    def _choose(self, item: WdField, selector: str, value: str) -> None:
        options = self._page.locator(selector)
        names = [t.strip() for t in options.all_inner_texts()]
        found = pick_option(names, [value])
        if found is None:
            self._close_lists()
            raise LookupError("no such option")
        options.nth(found).click(force=True)
        time.sleep(0.6)

    def read(self, item: WdField) -> str:
        now = next((f for f in self.fields() if f.key == item.key), None)
        return now.value if now is not None else ""

    # -- moving on -----------------------------------------------------------------------

    def errors(self) -> list[str]:
        where = (
            '[data-automation-id="errorMessage"], [role="alert"], '
            '[data-automation-id="errorBanner"], [data-automation-id="errorHeading"]'
        )
        texts = self._page.locator(where).all_inner_texts()
        found = [" ".join(t.split()) for t in texts if t.strip()]
        return [t for t in found if _COMPLAINT.search(t)]  # (an alert may be good news)

    def next(self) -> bool:
        before = self.step()
        self._close_lists()
        self._press("pageFooterNextButton")
        deadline = time.monotonic() + MOVE_WAIT
        while time.monotonic() < deadline:
            time.sleep(POLL)
            if self.step() != before or self.errors():
                break
        return self.step() != before

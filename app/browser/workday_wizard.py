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

from playwright.sync_api import Locator

from app.applying.workday import ENTRY_TITLES, WdField
from app.browser.playwright_browser import pick_option
from app.browser.workday import PlaywrightWorkdaySession

# (only the open list's options: closed ones from earlier answers stay in the page, hidden)
_DROPDOWN = (
    "ul[role=listbox]:not([data-automation-id=selectedItemList]) li[role=option] >> visible=true"
)
_PROMPT = '[data-automation-id="activeListContainer"] [data-automation-id="promptOption"]'
MAX_DEPTH = 4  # levels of a tree list to go down
SCROLL_PAUSE = 0.12  # seconds for a list to draw the rows a scroll brought into view
MAX_SCROLLS = 120  # a list of a few hundred fields shows six at a time
# scroll the open list of a search box one page down (the list is the nearest scrollable box)
_SCROLL_LIST = """dir => {
  const a = document.querySelector('[data-automation-id=activeListContainer]');
  if (!a) return false;
  let e = a;
  while (e && e.scrollHeight <= e.clientHeight + 2) e = e.parentElement;
  if (!e || e === document.body || e === document.documentElement) {
    e = [...a.querySelectorAll('*')].find(x => x.scrollHeight > x.clientHeight + 2);
  }
  if (!e) return false;
  e.scrollTop = dir === 0 ? 0 : e.scrollTop + Math.max(e.clientHeight * 0.9, 60);
  return true;
}"""
# where a posting is seen, best group first. A group is a whole name like these: a name that only
# has such a word inside ("104 Job Bank") is a site in a list, not a group to go down into
_GROUPS = (
    r"(online )?job (boards?|sites?)|job search( sites?)?",
    r"social( network| media)?( sites?)?",
    r"internet( posting| sources?)?|online( sources?)?|web ?sites?",
)


def _group(names: list[str], skip: set[str]) -> int | None:
    for pattern in _GROUPS:
        for i, name in enumerate(names):
            if name not in skip and re.fullmatch(pattern, " ".join(name.lower().split())):
                return i
    return None


SHORT_LIST = 12  # a list this short is all on screen: no need to type to find an option
OPEN_TRIES = 3
OPEN_WAIT = 2.5  # seconds more for a list that has not shown its options yet
UPLOAD_WAIT = 8.0  # seconds after a file is attached: Workday reads it and fills from it
LIST_WAIT = 1.2  # seconds for a list to open or to filter
MOVE_WAIT = 20.0  # seconds for "Save and Continue" to land on another step
POLL = 0.5
SKILL_WAIT = 5.0  # seconds for a skill's search results to be drawn
ADD_WAIT = 8.0  # seconds for an added entry's panel to be drawn
SEARCH_WAIT = 6.0  # seconds for the results of a typed search to be drawn
NO_ITEMS = "No Items."  # what a search list shows until something has been searched for
MAX_TRIES = 4  # places a posting may have been seen that are gone into before giving up
SCROLLED_WORDINGS = 3  # of the wordings wanted, how many are searched for and scrolled to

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
    .map(e => e.innerText.trim().replace(/\\s+/g, ' ').split(': ').pop());
  let control = 'other', element = '', options = [], value = '';
  const name = r => ((r.labels && r.labels[0]) ? r.labels[0].innerText : r.value).trim();
  const part = k => f.querySelector('[data-automation-id="dateSection' + k + '-input"]');
  const gm = [...f.querySelectorAll('[id]')]
    .map(e => /^([A-Za-z]+-\\d+)--/.exec(e.id)).find(Boolean);
  const group = gm ? gm[1] : '';
  const parts = [part('Month'), part('Day'), part('Year')].filter(Boolean);
  if (parts.length) {
    control = 'date'; element = f.getAttribute('data-automation-id');
    const v = parts.map(i => i.value);
    const two = x => (x.length === 1 ? '0' + x : x);
    value = v.every(x => x) ? v.map(two).join('/') : '';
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
          required: raw.includes('*'), control, element, options, value, group};
}).filter(f => f.key).concat([...document.querySelectorAll(
  '[data-automation-id="attachments-FileUpload"]')].map(box => {
    const id = box.getAttribute('aria-labelledby');
    const raw = ((id && document.getElementById(id)) || {innerText: 'Attachment'}).innerText;
    const items = box.parentElement.querySelectorAll('[data-automation-id^="file-upload-item"]');
    const names = [...items].map(e => e.innerText.trim().split('\\n')[0].trim()).join('\\n');
    return {key: 'attachments', label: raw.replace(/\\*/g, '').trim(), required: raw.includes('*'),
            control: 'file', element: '', options: [], value: names,
            group: ''};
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
                f["group"],
            )
            for f in found
        ]

    def _control(self, item: WdField):  # type: ignore[no-untyped-def]
        return self._page.locator(f'[id="{item.element}"]').first

    def _block(self, item: WdField) -> Locator:
        """The question's own block - among an entry's panels, the one in this item's panel
        (every job has a `formField-jobTitle`; its fields' ids start with the panel's)."""
        blocks = self._page.locator(f'[data-automation-id="formField-{item.key}"]')
        if item.group:
            blocks = blocks.filter(has=self._page.locator(f'[id^="{item.group}--"]'))
        return blocks.first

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

    def add_skills(self, item: WdField, names: list[str], limit: int) -> list[str]:
        added: list[str] = []
        box = self._control(item)
        for name in names:
            if len(added) >= limit:
                break
            self._close_lists()
            before = self._selected(item)
            box.evaluate("el => el.scrollIntoView({block: 'center'})")
            box.click(force=True)
            box.fill("")
            self._page.keyboard.type(name, delay=50)
            self._page.keyboard.press("Enter")
            wanted = name.lower().strip()
            deadline = time.monotonic() + SKILL_WAIT
            hits: list[int] = []
            while time.monotonic() < deadline and not hits:
                time.sleep(POLL)
                texts = [t.strip().lower() for t in self._page.locator(_PROMPT).all_inner_texts()]
                hits = [
                    i
                    for i, t in enumerate(texts)
                    if t == wanted or re.fullmatch(re.escape(wanted) + r" \([^)]*\)", t)
                ]
            if len(hits) == 1:
                self._press_option(hits[0])
                time.sleep(0.8)
                if self._selected(item) > before:
                    added.append(name)
                    continue
            box.fill("")
            self._close_lists()
        return added

    def search_options(self, item: WdField) -> tuple[str, ...]:
        """Every option of a search list, found by scrolling it a page at a time (it draws a
        few at a time and typing does not filter it). Nothing is chosen."""
        self._open(item)
        seen: dict[str, None] = {}
        idle = 0
        for _ in range(MAX_SCROLLS):
            names = [t.strip() for t in self._page.locator(_PROMPT).all_inner_texts()]
            before = len(seen)
            seen.update(dict.fromkeys(n for n in names if n))
            idle = 0 if len(seen) > before else idle + 1
            if idle >= 3 or not self._page.evaluate(_SCROLL_LIST, 1):
                break
            time.sleep(SCROLL_PAUSE)
        self._page.evaluate(_SCROLL_LIST, 0)
        self._close_lists()
        return tuple(seen)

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
        return [t.strip() for t in dict.fromkeys(texts) if t.strip() and t.strip() != NO_ITEMS]

    # -- writing -------------------------------------------------------------------------

    def write(self, item: WdField, value: str) -> None:
        if item.control in ("text", "textarea"):
            self._control(item).fill(value)
        elif item.control == "radio":
            labels = self._block(item).locator("input[type=radio]")
            found = pick_option(list(item.options), [value])
            if found is None:
                raise LookupError("no such option")
            try:
                labels.nth(found).check(force=True)
            except Exception:  # (a custom radio that ignores check: press it - or its label)
                labels.nth(found).evaluate(
                    "el => (el.labels && el.labels[0] ? el.labels[0] : el).click()"
                )
                time.sleep(0.3)
        elif item.control == "date":  # MM/DD/YYYY (or MM/YYYY, or YYYY): typed into the first
            first = (
                self._block(item)
                .locator(  # box, which moves on by itself
                    '[data-automation-id^="dateSection"][data-automation-id$="-input"]'
                )
                .first
            )
            first.focus()  # (the box lies under its display text: focus, not click)
            self._page.keyboard.type(value.replace("/", ""), delay=60)
            self._page.keyboard.press("Tab")
        elif item.control == "checks":
            wanted = [v for v in value.split("\n") if v.strip()]
            chosen = {pick_option(list(item.options), [w]) for w in wanted}
            if None in chosen:
                raise LookupError("no such option")
            boxes = self._block(item).locator("input[type=checkbox]")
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
        return self._block(item).locator('[data-automation-id="selectedItem"]').count()

    def _drill(self, item: WdField, value: str) -> None:
        """Choose one of the wanted wordings (one to a line, best first) from a search list.

        A list may be a tree ("Job Sites" > "LinkedIn"), long, or empty until something is typed
        (a school list shows "No Items." until a name is searched for and Enter is pressed). Each
        place is tried in turn: the wording where it shows; typed into the search box; scrolled to
        in a long list. Where none of them is, a group that is a place a posting is seen ("Job
        Board", "Social Network", "Internet") is gone into and looked through the same way; a
        group with nothing is left, and the next one tried from the top. A leaf that is not one of
        the wanted is taken back out at once: nothing is left chosen that was not asked for."""
        wanted = [v for v in value.split("\n") if v.strip()]
        before = self._selected(item)
        skip: set[str] = set()  # groups already gone into
        for attempt in range(MAX_TRIES):
            if attempt:  # (back to the top of the list)
                self._close_lists()
                self._open(item)
            for depth in range(MAX_DEPTH):
                got = self._take(item, wanted, before, skip, top=depth == 0)
                if got == "done":
                    return
                if got == "down":
                    continue
                names = self._offered(item)
                if depth and len(wanted) > 1 and len(names) == 1:
                    # a group with one thing in it ("Website" > "Workday.com"): that is the answer
                    self._press_option(0)
                    time.sleep(LIST_WAIT)
                    if self._selected(item) > before:
                        return
                group = _group(names, skip) if len(wanted) > 1 else None
                if group is None:
                    break
                skip.add(names[group])
                self._press_option(group)
                time.sleep(LIST_WAIT)
                if self._selected(item) > before:  # (a leaf, not a group: not a wanted one)
                    self._unselect(item)
                    break
            if len(wanted) == 1:
                break
        self._close_lists()
        raise LookupError("no such option")

    def _take(
        self, item: WdField, wanted: list[str], before: int, skip: set[str], *, top: bool
    ) -> str:
        """Try the wanted wordings at this level of the list: "done" when one is chosen, "down"
        when one was a group and the list now shows what is in it, "" when none is here."""
        for n, wording in enumerate(wanted):
            if not self._page.locator(_PROMPT).count():  # (a search that found nothing closed it)
                self._open(item)
            names = self._offered(item)
            found = pick_option(names, [wording])
            if found is not None and names[found] in skip:
                continue
            looked = n < SCROLLED_WORDINGS or wording.lower() == "other"  # (the rest: where shown)
            if found is None and looked and top:  # (a search looks through every level)
                found = self._search_pick(item, wording)
            if found is None and looked and self._scroll_click(wording):
                found = -1  # (pressed already)
            if found is None:
                continue
            name = wording
            if found >= 0:
                name = self._offered(item)[found]
                self._press_option(found)
            time.sleep(LIST_WAIT)
            if self._selected(item) > before:
                if self._holds(item, wanted):
                    return "done"
                self._unselect(item)  # (a leaf, but not mine: taken back)
                continue
            skip.add(name)
            return "down"
        return ""

    def _search_pick(self, item: WdField, wording: str) -> int | None:
        """Type the wording into the list's search box and press Enter; the row among the results
        that is the wording, or None. (The search looks through every level of a tree.)"""
        box = self._control(item)
        try:
            box.click(force=True)
            self._page.keyboard.press("ControlOrMeta+A")
            self._page.keyboard.press("Backspace")
            self._page.keyboard.type(wording, delay=40)
            self._page.keyboard.press("Enter")
        except Exception:
            return None
        deadline = time.monotonic() + SEARCH_WAIT
        names: list[str] = []
        while time.monotonic() < deadline:
            time.sleep(POLL)
            names = self._offered(item)
            if names:
                break
        found = pick_option(names, [wording])
        if found is None:  # (nothing here: the box is emptied so the list shows its levels again)
            self._page.keyboard.press("ControlOrMeta+A")
            self._page.keyboard.press("Backspace")
            time.sleep(LIST_WAIT)
        return found

    def _press_option(self, index: int) -> None:
        """Press a list row with the real mouse (a tree's branch opens only for that)."""
        row = self._page.locator(_PROMPT).nth(index)
        row.scroll_into_view_if_needed()
        row.hover()
        time.sleep(0.2)
        self._page.mouse.down()
        self._page.mouse.up()

    def _scroll_click(self, value: str) -> bool:
        """Scroll the open list down page by page looking for the wanted option, and click it
        where it shows. False (the list put back at the top) when it has no such option."""
        seen: set[str] = set()
        idle = 0
        for _ in range(MAX_SCROLLS):
            names = [t.strip() for t in self._page.locator(_PROMPT).all_inner_texts()]
            found = pick_option(names, [value])
            if found is not None:
                self._press_option(found)
                return True
            fresh = set(names) - seen
            seen |= fresh
            idle = 0 if fresh else idle + 1
            if idle >= 3 or not self._page.evaluate(_SCROLL_LIST, 1):
                break
            time.sleep(SCROLL_PAUSE)
        self._page.evaluate(_SCROLL_LIST, 0)
        time.sleep(0.3)
        return False

    def _holds(self, item: WdField, wanted: list[str]) -> bool:
        now = self._now(item)
        names = (now.value if now else "").split("\n")
        return pick_option([n for n in names if n], wanted) is not None

    def _unselect(self, item: WdField) -> None:
        chip = self._block(item).locator('[data-automation-id="DELETE_charm"]')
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

    def _now(self, item: WdField) -> WdField | None:
        return next((f for f in self.fields() if f.key == item.key and f.group == item.group), None)

    def read(self, item: WdField) -> str:
        now = self._now(item)
        return now.value if now is not None else ""

    # -- entries (work history, schools) ---------------------------------------------------

    def has_section(self, section: str) -> bool:
        title = ENTRY_TITLES.get(section, "")
        found = self._page.evaluate(
            "t => [...document.querySelectorAll('h4')].some(e => e.innerText.trim() === t)", title
        )
        return bool(found)

    def entry_count(self, section: str) -> int:
        found = self._page.evaluate(
            """p => new Set([...document.querySelectorAll('[id^="' + p + '-"]')]
              .map(e => (/^([A-Za-z]+-\\d+)--/.exec(e.id) || [])[1]).filter(Boolean)).size""",
            section,
        )
        return int(found)

    def add_entry(self, section: str) -> int:
        """Press the "Add" under the section's heading ("Add Another" once there is a panel):
        the first add button after the heading in the page."""
        before = self.entry_count(section)
        title = ENTRY_TITLES.get(section, "")
        marked = self._page.evaluate(
            """t => {
              const h = [...document.querySelectorAll('h4')].find(e => e.innerText.trim() === t);
              const b = h && [...document.querySelectorAll('[data-automation-id=add-button]')]
                .find(x => h.compareDocumentPosition(x) & Node.DOCUMENT_POSITION_FOLLOWING);
              if (!b) return false;
              document.querySelectorAll('[data-wd-add]')
                .forEach(e => e.removeAttribute('data-wd-add'));
              b.setAttribute('data-wd-add', '1'); return true;
            }""",
            title,
        )
        if not marked:
            return before
        button = self._page.locator("[data-wd-add]").first
        button.evaluate("el => el.scrollIntoView({block: 'center'})")
        time.sleep(0.3)
        button.click()
        deadline = time.monotonic() + ADD_WAIT
        while time.monotonic() < deadline:
            time.sleep(POLL)
            if self.entry_count(section) > before:
                break
        return self.entry_count(section)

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

"""The signed-in Workday application wizard in a tab (roadmap 3.8c).

Written from what a real tenant's My Information step showed (2026-12-06, read before typing):
every question is a `formField-<key>` block with one control inside - a text box, radios, a
button that opens a list (`aria-haspopup=listbox`, the options are `li[role=option]`), a search
box that opens a list of `promptOption`s (`data-uxi-widget-type=selectinput`), a tick box. The
footer's "Save and Continue" (`pageFooterNextButton`) sits under the same kind of overlay as the
sign-in buttons and is pressed the same way. The same footer button says "Submit" on the Review
step: `submit` presses it only then, and only when the caller (an ATS that has earned auto-submit)
asks.
"""

from __future__ import annotations

import re
import time

from playwright.sync_api import Locator

from app.applying.challenge import PageSignals
from app.applying.dates import date_parts
from app.applying.workday import ENTRY_TITLES, WdField, source_rank
from app.browser.playwright_browser import _VISIBLE_TEXT, TEXT_CHARS, pick_option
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
    r"social( network| media)?( sites?)?|media( sources?)?",
    r"(online )?job (boards?|sites?)|job search( sites?)?",
    r"internet( posting| sources?)?|online( sources?)?|web ?sites?",
)


# the wordings that say only "somewhere on the internet", not a named place like LinkedIn: tried
# after the named places have been looked for in every group a posting is seen in
_GENERIC = re.compile(
    r"(online )?job (boards?|sites?)|internet( posting)?|online|(company |careers? )?web ?sites?"
    r"|(company )?careers? (site|page)|other"
)


def _leaf(text: str) -> str:
    """A row inside a group is drawn with the group's name ("Social Network: Linkedin"): its own
    name is what comes after."""
    return text.strip().rsplit(": ", 1)[-1].strip()


def _words(text: str) -> str:
    return " ".join("".join(c if c.isalnum() else " " for c in text.lower()).split())


def _same(shown: str, wording: str) -> bool:
    """Is this row the wording, and not just something that starts with it? ("Computer Science"
    is not "Computer Science and Systems Engineering".) A multi-language name counts by its first
    part: "Other / Autre / Sonstige / Otras" is "Other"."""
    want = _words(wording)
    return bool(want) and want in (_words(shown), _words(shown.split(" / ")[0]))


def _exact(names: list[str], wording: str) -> int | None:
    return next((i for i, n in enumerate(names) if _same(n, wording)), None)


def _generic(wording: str) -> bool:
    return bool(_GENERIC.fullmatch(" ".join(wording.lower().split())))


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
AUTO = -1  # a search that Enter answered by itself: the box has the option already
NO_ITEMS = "No Items."  # what a search list shows until something has been searched for
MAX_PLACES = 6  # rows of a list tried as a last-resort "how did you hear"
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
  const text = f.querySelector(
    'input[type=text], input[type=url], input[type=email], input[type=tel], input[type=search], '
    + 'input[type=number], input:not([type])');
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
  })).concat([...document.querySelectorAll('[data-automation-id$="-FileUpload"]')]
    .filter(box => box.getAttribute('data-automation-id') !== 'attachments-FileUpload')
    .map(box => {
      const id = box.getAttribute('data-automation-id');
      const wrap = box.closest('[data-automation-id^="formField"]') || box.parentElement;
      const raw = (wrap.innerText || '').split('\\n').map(t => t.trim()).find(Boolean) || 'Upload';
      const items = wrap.querySelectorAll('[data-automation-id^="file-upload-item"]');
      const names = [...items].map(e => e.innerText.trim().split('\\n')[0].trim()).join('\\n');
      const short = id.replace('-FileUpload', '').slice(-8);
      return {key: 'upload-' + short, label: raw.replace(/\\*/g, '').trim(),
              required: raw.includes('*'), control: 'file', element: id, options: [],
              value: names, group: ''};
    }))"""


# a chip that is a second copy of one in the same list: its "x" is pressed (the name, or null)
_DROP_DUPLICATE_CHIP = """() => {
  const seen = new Set();
  for (const e of document.querySelectorAll('[data-automation-id=selectedItem]')) {
    const where = e.parentElement ? (e.parentElement.id || e.parentElement.className) : '';
    const key = where + '|' + e.innerText.trim().toLowerCase();
    const x = e.querySelector('[data-automation-id=DELETE_charm]');
    if (seen.has(key) && x) { x.click(); return key; }
    seen.add(key);
  }
  return null;
}"""
# one "Websites N" panel's Delete button (true when one was pressed): the first that is blank
# or repeats an earlier panel's address, else the last
_DROP_WEBSITE_PANEL = """() => {
  const panels = [...document.querySelectorAll('h5')]
    .filter(e => /^(Websites|Portfolio \\/ Website) \\d+$/.test(e.innerText.trim()))
    .map(e => e.parentElement);
  const seen = new Set();
  const extra = panels.find(p => {
    const box = p.querySelector('input');
    if (!box) return false;
    const url = box.value.trim().toLowerCase().replace(/\\/+$/, '');
    if (!url || seen.has(url)) return true;
    seen.add(url);
    return false;
  });
  const gone = extra || panels[panels.length - 1];
  const button = gone && [...gone.querySelectorAll('button')]
    .find(b => /Delete/.test(b.innerText));
  if (!button) return false;
  button.click();
  return true;
}"""


def _date_digits(value: str, sections: int) -> str:
    """What is typed into a date box that moves on by itself: MMDDYYYY for three sections,
    MMYYYY for two, YYYY for one. A date the profile keeps as "2027-05-24" (or "2027-05") is
    turned round; one already written with slashes ("05/24/2027") is typed as it is."""
    if (parts := date_parts(value)) is not None:
        year, month, day = parts
        if month is None:
            return str(year)
        return {
            3: f"{month:02d}{day or 1:02d}{year}",
            2: f"{month:02d}{year}",
        }.get(sections, str(year))
    return value.replace("/", "")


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
        held = {s.strip().lower() for s in self.read(item).split("\n")}  # (saved on the account)
        for name in names:
            if len(added) >= limit:
                break
            if name.lower().strip() in held or any(
                h.startswith(name.lower().strip() + " (") for h in held
            ):
                continue  # already there: adding it again is the page's "duplicate skills" error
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

    def clear_duplicates(self, errors: list[str]) -> bool:
        said = " ".join(errors).lower()
        done = False
        if "duplicate skill" in said:
            for _ in range(60):  # (a chip at a time: the list is drawn again after each)
                name = self._page.evaluate(_DROP_DUPLICATE_CHIP)
                if not name:
                    break
                done = True
                time.sleep(0.7)
        # (one panel a call, so that only as many go as it takes for the page to accept the rest:
        # taking all of them at once left a form with no website on it, 2026-12-16)
        if "duplicate website" in said and self._page.evaluate(_DROP_WEBSITE_PANEL):
            done = True
            time.sleep(1.2)
        return done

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
        return [_leaf(t) for t in dict.fromkeys(texts) if t.strip() and t.strip() != NO_ITEMS]

    # -- writing -------------------------------------------------------------------------

    def write(self, item: WdField, value: str) -> str | None:
        """Write the control. The name of the row chosen when it is none of the wordings given
        (the last resort of "how did you hear"), so that the read-back knows what to expect."""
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
            boxes = self._block(item).locator(
                '[data-automation-id^="dateSection"][data-automation-id$="-input"]'
            )
            self._page.keyboard.type(_date_digits(value, boxes.count()), delay=60)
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
            want = value.lower() == "true"
            box = self._control(item)
            try:
                box.set_checked(want, force=True)
            except Exception:
                # (a tick the page ignores when it is clicked by script - Conagra's terms - answers
                # a pointer that moves onto it and presses, as a hand would, 2026-12-16)
                if box.is_checked() != want:
                    box.scroll_into_view_if_needed()
                    box.hover()
                    time.sleep(0.3)
                    self._page.mouse.down()
                    self._page.mouse.up()
                    time.sleep(0.6)
        elif item.control == "dropdown":
            self._open(item)
            if len(self._offered(item)) > SHORT_LIST:
                self._page.keyboard.type(value[:8], delay=40)  # (a long list shows what is typed)
                time.sleep(0.6)
            self._choose(item, _DROPDOWN, value)
        elif item.control == "search":
            # (a box holds one choice and a new one replaces it, so the count of choices does not
            # move: what is there is taken out first, or nothing pressed can be told apart from a
            # group - "Heidrick & Struggles" was once left chosen that way, 2026-12-16)
            if self._selected(item):
                self._unselect(item)
            self._open(item)
            try:
                self._drill(item, value)
            except LookupError:
                if item.key != "source":
                    raise
                return self._any_place(item)
        elif item.control == "file":
            inside = f'[data-automation-id="{item.element}"] ' if item.element else ""
            self._page.locator(
                inside + '[data-automation-id="file-upload-input-ref"]'
            ).first.set_input_files(value)
            time.sleep(UPLOAD_WAIT)  # (Workday reads the file and fills sections from it)
        else:
            raise LookupError("a control I don't write")
        return None

    def _any_place(self, item: WdField) -> str:
        """None of my wordings is offered: the best row that is a place and claims nothing about
        me, at the top of the list or inside a group. LookupError when there is none."""
        self._to_top(item)
        ranked = [(source_rank(n), n) for n in self._offered(item)]
        ranked.sort(key=lambda row: (row[0] is None, row[0] or 0))  # (places first, then groups)
        for _, name in ranked[:MAX_PLACES]:
            if source_rank(name, in_place=True) is None:  # "Referral", "Events": not gone into
                continue
            chosen = self._take(item, name, in_place=source_rank(name) is not None, depth=0)
            if chosen is not None:
                return chosen
        self._close_lists()
        raise LookupError("no such option")

    def _take(self, item: WdField, name: str, *, in_place: bool, depth: int) -> str | None:
        """Press the row; keep it if it is an honest place, or go into the group it opens."""
        if depth == 0:
            self._to_top(item)
        before = self._selected(item)
        if self._press_named(name) is None:
            return None
        time.sleep(LIST_WAIT)
        if self._selected(item) > before:
            if source_rank(name, in_place=in_place and depth > 0) is None:
                self._unselect(item)
                return None
            now = self._now(item)
            return now.value.split("\n")[0] if now and now.value else name
        if depth >= MAX_DEPTH:
            return None
        inside = [n for n in self._offered(item) if n != name]
        ranked = [(source_rank(n, in_place=in_place), n) for n in inside]
        for _, leaf in sorted((r, n) for r, n in ranked if r is not None)[:MAX_PLACES]:
            chosen = self._take(item, leaf, in_place=in_place, depth=depth + 1)
            if chosen is not None:
                return chosen
        return None

    def _selected(self, item: WdField) -> int:
        return self._block(item).locator('[data-automation-id="selectedItem"]').count()

    def _drill(self, item: WdField, value: str) -> None:
        """`_drill_in`, and when nothing wanted was found, nothing is left chosen: a row pressed
        while looking (a list's first rows are tried as groups) can register after the check
        that takes it back, and a field of study then held "Archaeology" for a computer
        scientist."""
        before = self._selected(item)
        try:
            self._drill_in(item, value)
        except LookupError:
            wanted = [v for v in value.split("\n") if v.strip()]
            time.sleep(LIST_WAIT)
            if self._selected(item) > before and not self._holds(item, wanted):
                self._unselect(item)
            raise

    def _drill_in(self, item: WdField, value: str) -> None:
        """Choose one of the wanted wordings (one to a line, best first) from a search list.

        A list may be a tree ("Social Network" > "Linkedin"), very long, or empty until something
        is typed (a school list shows "No Items." until a name is searched for and Enter pressed).
        With one wording, that wording is looked for and nothing else. With several (how I heard
        of the job): the named places (LinkedIn, Indeed, Handshake) where the list starts, then
        inside each group a posting is seen in - social networks first, then job boards, then the
        internet - and only then the plain ones ("Internet posting", "Website", "Other"). A group
        is looked through once, in one pass; one with nothing wanted is left. A leaf that is not
        one of the wanted is taken back out: nothing is left chosen that was not asked for (what
        may be chosen instead, when nothing wanted is there, is `_any_place`'s to say)."""
        wanted = [v for v in value.split("\n") if v.strip()]
        before = self._selected(item)
        skip: set[str] = set()  # groups already gone into
        if len(wanted) == 1:
            if self._reach(item, wanted, wanted, before, skip, top=True) != "done":
                self._close_lists()
                raise LookupError("no such option")
            return
        named = [w for w in wanted if not _generic(w)]
        plain = [w for w in wanted if _generic(w)]
        if self._reach(item, named, wanted, before, skip, top=True) == "done":
            return
        for _ in range(MAX_TRIES):
            self._to_top(item)
            names = self._offered(item)
            group = _group(names, skip)
            if group is None:
                break
            skip.add(names[group])
            self._press_option(group)
            time.sleep(LIST_WAIT)
            if self._selected(item) > before:  # (a leaf, after all)
                if self._holds(item, wanted):
                    return
                self._unselect(item)
                continue
            here = [*named, *(w for w in plain if w.lower() == "other")]
            got = ""
            for _depth in range(MAX_DEPTH):  # (a group may hold groups)
                got = self._reach(item, here, wanted, before, skip, top=False)
                if got != "down":
                    break
            if got == "done":
                return
        self._to_top(item)
        got = self._reach(item, plain, wanted, before, skip, top=True)
        if got in ("done", "down") and self._selected(item) > before:
            return
        self._close_lists()
        raise LookupError("no such option")

    def _to_top(self, item: WdField) -> None:
        """The list closed and opened again: it starts at its first level."""
        self._close_lists()
        self._open(item)

    def _reach(
        self,
        item: WdField,
        words: list[str],
        wanted: list[str],
        before: int,
        skip: set[str],
        *,
        top: bool,
    ) -> str:
        """Look for one of `words` (best first) in the open list - where it shows, then (at the
        start of a list that shows nothing yet) typed into the search box, then by scrolling the
        list once from top to bottom - and press it. "done" when it is chosen, "down" when it
        was a group and the list now shows what is in it, "" when none is here."""
        if not self._page.locator(_PROMPT).count():  # (a search that found nothing closed it)
            self._open(item)
        names = self._offered(item)
        for wording in words:
            found = _exact(names, wording)
            if found is not None and names[found] not in skip:
                return self._pressed(item, wording, wanted, before, skip)
        if top and (not names or len(wanted) == 1):  # (a school, a field of study: searched for)
            for wording in words[:SCROLLED_WORDINGS]:
                found = self._search_pick(item, wording)
                if found == AUTO:
                    return self._pressed(item, wording, wanted, before, skip, pressed=True)
                if found is not None:
                    return self._pressed(item, wording, wanted, before, skip)
        hit = self._scroll_any(words)
        if hit is not None:
            return self._pressed(item, hit, wanted, before, skip, pressed=True)
        return ""

    def _pressed(
        self,
        item: WdField,
        wording: str,
        wanted: list[str],
        before: int,
        skip: set[str],
        *,
        pressed: bool = False,
    ) -> str:
        """Press the row that is the wording (found again by its text at this moment: the rows
        of a list shift while it loads, so a place remembered from a moment ago is not trusted),
        then see what the box holds."""
        if not pressed:
            shown = self._press_named(wording)
            if shown is None:
                return ""
            skip_name = shown
        else:
            skip_name = wording
        time.sleep(LIST_WAIT)
        if self._selected(item) > before:
            if self._holds(item, wanted):
                return "done"
            self._unselect(item)  # (a leaf, but not mine: taken back)
            return ""
        skip.add(skip_name)
        return "down"

    def _press_named(self, wording: str) -> str | None:
        """Press the open list's row that is the wording; the text it showed, or None."""
        names = [_leaf(t) for t in self._page.locator(_PROMPT).all_inner_texts()]
        found = _exact(names, wording)
        if found is None:
            return None
        self._press_option(found)
        return names[found]

    def _scroll_any(self, words: list[str]) -> str | None:
        """Scroll the open list once, top to bottom, noting which of `words` it has; then press
        the best of them. (One pass for all the wordings: a list of hundreds of sites is not
        scrolled once per wording.) The wording pressed, or None."""
        best: int | None = None
        seen: set[str] = set()
        idle = 0
        for _ in range(MAX_SCROLLS):
            names = [_leaf(t) for t in self._page.locator(_PROMPT).all_inner_texts()]
            for i, wording in enumerate(words):
                if _exact(names, wording) is not None and (best is None or i < best):
                    best = i
            if best == 0:
                break
            fresh = set(names) - seen
            seen |= fresh
            idle = 0 if fresh else idle + 1
            if idle >= 3 or not self._page.evaluate(_SCROLL_LIST, 1):
                break
            time.sleep(SCROLL_PAUSE)
        self._page.evaluate(_SCROLL_LIST, 0)
        time.sleep(0.3)
        if best is not None and self._scroll_click(words[best]):
            return words[best]
        return None

    def _search_pick(self, item: WdField, wording: str) -> int | None:
        """Type the wording into the list's search box and press Enter. The row among the results
        that is the wording; AUTO (-1) when Enter chose it by itself (a single match is taken at
        once); None when there is no such option. (A tree is searched at every level.)"""
        box = self._control(item)
        before = self._selected(item)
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
        steady = 0
        while time.monotonic() < deadline:
            time.sleep(POLL)
            if self._selected(item) > before:
                return AUTO
            now = self._offered(item)
            if now and _exact(now, wording) is not None:
                return _exact(now, wording)  # (it is here: no need to wait for the rest)
            if self._nothing_found():
                break
            # (the rows arrive in batches: wait until the same rows have been shown twice running)
            steady = steady + 1 if now and now == names else 0
            names = now
            if steady >= 2:
                break
        found = _exact(names, wording)
        if found is None:  # (nothing here: the box is emptied so the list shows its levels again)
            self._page.keyboard.press("ControlOrMeta+A")
            self._page.keyboard.press("Backspace")
            time.sleep(LIST_WAIT)
        return found

    def _nothing_found(self) -> bool:
        """Did the search say so? ("No matches found")"""
        try:
            shown = self._page.locator('[data-automation-id="activeListContainer"]')
            return "no matches found" in shown.first.inner_text(timeout=500).lower()
        except Exception:
            return False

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
            names = [_leaf(t) for t in self._page.locator(_PROMPT).all_inner_texts()]
            if _exact(names, value) is not None and self._press_named(value) is not None:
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
        names = [n for n in (now.value if now else "").split("\n") if n]
        return any(_exact(names, w) is not None for w in wanted)

    def clear(self, item: WdField) -> None:
        self._unselect(item)

    def _unselect(self, item: WdField) -> None:
        chip = self._block(item).locator('[data-automation-id="DELETE_charm"]')
        for _ in range(chip.count()):
            # (a script click, not the pointer: a pointer click leaves the pointer where the
            # list opens again, and the next press chose whatever row was under it)
            chip.first.evaluate("el => el.click()")
            time.sleep(0.5)
        self._close_lists()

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
        titles = list(ENTRY_TITLES.get(section, ()))
        found = self._page.evaluate(
            "ts => [...document.querySelectorAll('h4')].some(e => ts.includes(e.innerText.trim()))",
            titles,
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
        titles = list(ENTRY_TITLES.get(section, ()))
        marked = self._page.evaluate(
            """ts => {
              const h = [...document.querySelectorAll('h4')]
                .find(e => ts.includes(e.innerText.trim()));
              const b = h && [...document.querySelectorAll('[data-automation-id=add-button]')]
                .find(x => h.compareDocumentPosition(x) & Node.DOCUMENT_POSITION_FOLLOWING);
              if (!b) return false;
              document.querySelectorAll('[data-wd-add]')
                .forEach(e => e.removeAttribute('data-wd-add'));
              b.setAttribute('data-wd-add', '1'); return true;
            }""",
            titles,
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

    # -- Submit (3.8e) ---------------------------------------------------------------------

    def submit_label(self) -> str:
        """What the footer's button says now ("Save and Continue" on a step, "Submit" on Review)."""
        try:
            return " ".join(self._aid("pageFooterNextButton").first.inner_text().split())
        except Exception:
            return ""

    def submit(self) -> None:
        """Press the footer's button - but only on the Review step and only when it says Submit
        (never "Save and Continue": pressing that is `next`)."""
        if "review" not in self.step().lower() or self.submit_label().lower() != "submit":
            raise LookupError("not on the Review step with a Submit button")
        self._close_lists()
        self._press("pageFooterNextButton")

    def signals(self) -> PageSignals:
        """The address, the title and the start of the visible text: what tells a confirmation
        page from the form. Only looks."""
        text = self._page.evaluate(_VISIBLE_TEXT, TEXT_CHARS)
        return PageSignals(self._page.url, self._page.title(), str(text))

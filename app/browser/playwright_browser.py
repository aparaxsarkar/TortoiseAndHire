"""Playwright attached to the dedicated Chrome: the `Browser` and `FormPage` ports (roadmap 3.1).

`PlaywrightBrowser.connect(endpoint)` attaches to a Chrome that is already running
(`ChromeLauncher`), over CDP - it does not start or own it, and `close()` only detaches.
One tab per job (`new_page`), opened in the profile's own context so its sign-ins apply.
Values are written the way a person would (typing, choosing, ticking, attaching) and read
back from the element, so `verify` checks what the page really holds.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import replace
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, Any, Self
from urllib.parse import urlparse

from playwright.sync_api import Browser as PlaywrightBrowserHandle
from playwright.sync_api import BrowserContext, Frame, Locator, Page, Playwright, sync_playwright
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from app.applying.challenge import FrameInfo, PageSignals
from app.applying.driver import TAG_PREFIX
from app.applying.mail import RECEIPT_QUERY, WORKDAY_SENDERS, receipt_sender
from app.applying.ports import FormPage
from app.applying.types import LiveQuestion, PlanField, ValueTooLong
from app.browser.gmail import GmailMailbox
from app.browser.window import raise_chrome

if TYPE_CHECKING:
    from app.browser.workday import PlaywrightWorkdaySession
    from app.browser.workday_wizard import PlaywrightWorkdayWizard

SUGGEST_READS = 8  # times the suggestions are read before the first that names the city is taken
SUGGEST_SETTLE_MS = 600  # between those reads
SUGGEST_WAIT_MS = 8_000  # for a place box's suggestions, per query
TIMEOUT_MS = 8_000
TEXT_CHARS = 4_000  # how much of the page's text `signals` reads
# the text of any pop-up first (Workday's "Congratulations! Your application has been
# successfully submitted" sits in a dialog on top of a page of job listings, far past the first
# thousand characters), then the start of the page
_VISIBLE_TEXT = """n => {
  const dialogs = '[role=dialog], [role=alertdialog], [data-automation-id=popUpDialog], '
    + '[data-automation-id=candidateHomeTaskModal]';
  const pop = [...document.querySelectorAll(dialogs)]
    .map(e => (e.innerText || '').trim()).filter(Boolean).join('\\n');
  return (pop + '\\n' + (document.body?.innerText ?? '')).slice(0, n);
}"""

# Ashby's own block after a submit: the employer writes what it says ("Thank you for choosing to
# spend some time embarking on this adventure"), so the words can't be matched
_ASHBY_SUCCESS = "() => !!document.querySelector('.ashby-application-form-success-container')"

# is the element - and every ancestor - opaque? (Playwright's is_visible() counts opacity 0 as
# visible; an invisible reCAPTCHA's challenge frame is hidden that way.)
# the names of the form's required controls that hold nothing (a radio / checkbox group counts
# as done when one of its boxes is ticked)
_EMPTY_REQUIRED = """() => {
  const seen = new Set(), empty = [];
  const where = 'form [required], .ashby-application-form-field-entry [required]';
  for (const el of document.querySelectorAll(where)) {
    const name = el.name || el.id; if (!name || seen.has(name)) continue; seen.add(name);
    if (el.type === 'radio' || el.type === 'checkbox') {
      const group = document.querySelectorAll(`input[name="${CSS.escape(name)}"]`);
      if (![...group].some(g => g.checked)) empty.push(name);
    } else if (el.type === 'file') { if (!(el.files && el.files.length)) empty.push(name); }
    else if (!el.value || !el.value.trim()) empty.push(name);
  }
  // Ashby marks what is required on the question's title, not on the control: look at those
  for (const e of document.querySelectorAll('[data-field-path]')) {
    const title = e.querySelector('label.ashby-application-form-question-title');
    const path = e.getAttribute('data-field-path');
    if (!title || !/_required_/.test(title.className) || empty.includes(path)) continue;
    if (e.querySelector('input[type=file]')) continue;
    let answered;
    if (e.querySelector('.ashby-application-form-input-yesno')) {
      answered = !!e.querySelector('button[aria-pressed=true]');
    } else if (e.querySelector('input[type=radio], input[type=checkbox]')) {
      answered = !!e.querySelector('input:checked');
    } else {
      const boxes = [...e.querySelectorAll('input:not([type=hidden]), textarea')];
      answered = boxes.length === 0 || boxes.some(i => i.value && i.value.trim());
    }
    if (!answered) empty.push(path);
  }
  return empty;
}"""

# the questions on an Ashby page: its key, the words, whether it is required, and the control it
# turned out to be (with the options a list of ticks or buttons offers)
_LIVE_QUESTIONS = """() => {
  const entries = document.querySelectorAll('[data-field-path]');
  const yesno = '.ashby-application-form-input-yesno';
  const texts = 'input[type=text], input[type=email], input[type=tel], input[type=url]';
  return [...entries].map(e => {
    const key = e.getAttribute('data-field-path') || '';
    // (the survey's questions are plain labels in a fieldset, not the form's titled entries)
    const title = e.querySelector('label.ashby-application-form-question-title')
      || e.querySelector('fieldset > label, legend') || e.querySelector('label[for="' + key + '"]');
    const required = !!title && /_required_/.test(title.className);
    const own = [...e.querySelectorAll('label')].filter(l => l !== title && l.htmlFor !== key)
      .map(l => l.innerText.trim()).filter(t => t);
    let control = 'other', options = [];
    if (e.querySelector(yesno)) {
      control = 'yesno';
      options = [...e.querySelectorAll(yesno + ' button')].map(b => b.innerText.trim());
    } else if (e.querySelector('textarea')) control = 'textarea';
    else if (e.querySelector('input[type=radio]')) { control = 'single'; options = own; }
    else if (e.querySelector('input[type=checkbox]')) { control = 'multi'; options = own; }
    else if (e.querySelector('input[type=file], [role=combobox]')) control = 'other';
    else if (e.querySelector(texts + ', input:not([type])')) control = 'text';
    return {key, label: title ? title.innerText.trim() : '', required, control, options};
  }).filter(q => q.key);
}"""

# Lever's demographic surveys (2026-12-07): a survey for the country picked in "What is your
# location?" shows its questions - radios / ticks named `surveysResponses[<survey>][responses]
# [fieldN]` inside `li.application-question` - only once that country is chosen
_LEVER_LIVE = """() => {
  const els = [...document.querySelectorAll('[name^="surveysResponses["]')]
    .filter(e => e.offsetParent && e.type !== 'hidden');
  return [...new Set(els.map(e => e.name))].map(name => {
    const mine = els.filter(e => e.name === name);
    const block = mine[0].closest('li.application-question') || mine[0].parentElement;
    const title = block.querySelector('.application-label .text, .application-label');
    const label = title ? title.innerText.replace(/\u2731/g, '').trim() : '';
    const required = !!block.querySelector('.application-label .required') || mine[0].required;
    const kind = mine[0].type;
    const control = kind === 'radio' ? 'single' : kind === 'checkbox' ? 'multi'
      : mine[0].tagName === 'TEXTAREA' ? 'textarea' : kind === 'text' ? 'text' : 'other';
    const options = mine.map(e => (e.closest('label')?.innerText || e.value || '').trim());
    return {key: name, label, required, control, options: control === 'text' ? [] : options};
  }).filter(q => q.label);
}"""

_OPAQUE = """el => { for (let n = el; n; n = n.parentElement) {
  if (parseFloat(getComputedStyle(n).opacity) === 0) return false } return true }"""


# Greenhouse's dropdowns (react-select): the chosen value / values shown next to the input
_COMBO_SINGLE = (
    "el => el.closest('.select__control')?.querySelector('.select__single-value')?.innerText ?? ''"
)
_COMBO_MULTI = (
    "el => [...(el.closest('.select__control')?.querySelectorAll('.select__multi-value__label')"
    " ?? [])].map(n => n.innerText)"
)
OPTION = ".select__option"
ASHBY_OPTION = "[role=option]"  # Ashby's dropdown and search results
ASHBY_YESNO = ".ashby-application-form-input-yesno"
ASHBY_COMBO = "input[role=combobox]"
SUBMIT_NAME = re.compile(r"^\s*submit( application)?\s*$", re.I)
SUBMIT_BUTTON = 'button:text-matches("^\\s*submit( application)?\\s*$", "i")'
ASHBY_TITLE = ".ashby-application-form-question-title"
NO_OPTIONS = ".select__menu-notice"  # "No options": what a search that found nothing shows
SEARCH_SETTLE_MS = 800  # a live search answers each key press: let the last answer arrive
SETTLE_TRIES = 20  # x 100 ms: how long a picked option may take to show in its box
SEARCH_RETRY_MS = 4_000  # how long a second or third search is given to show options
SEARCH_GRACE_MS = 1_500  # how long a search that shows "No options" may still be loading
MAX_ENTRIES = 5  # most "add another" presses for one field
# a place box's words - nothing when the page holds no pick behind them: Lever keeps the chosen
# suggestion in a hidden field and refuses the form without it, whatever the box shows
_PICKED_PLACE = (
    "el => { const pick = el.name === 'location'"
    " && document.querySelector('input[name=selectedLocation]');"
    " return pick && !pick.value ? '' : el.value }"
)
CODE_BOX = 'input[id^="security-input-"]:visible'  # Greenhouse's emailed code: a box per character
FILE_CHIP = ".file-upload__filename p"  # Greenhouse: the attached file's name, shown after upload


def _norm(text: str) -> str:
    """Words only, lower case; "&" is the word "and" (a list says "Electrical & Computer
    Engineering", a profile "Electrical and Computer Engineering": the same name)."""
    text = text.lower().replace("&", " and ")
    return " ".join("".join(c if c.isalnum() else " " for c in text).split())


def pick_option(texts: list[str], wanted: list[str]) -> int | None:
    """Which of the page's options says one of the wordings in `wanted` (best first). In order
    of trust: an option that equals a wording; one that names the same campus ("X - New
    Brunswick" is "Y, the State University - New Brunswick", never another campus); one that
    starts with a wording. The last two count only when exactly one option qualifies - two
    campuses starting the same way is a guess, and a guess is a failure. None when no option
    does."""
    options = [_norm(t) for t in texts]
    wordings = [w for w in wanted if w.strip()]
    for want in map(_norm, wordings):
        for i, option in enumerate(options):
            if option == want:
                return i
    for raw in wordings:
        name, sep, campus = raw.rpartition(" - ")
        if not sep:
            continue
        head, tail = _norm(name).split(" ")[:1], _norm(campus)
        hits = [
            i for i, o in enumerate(options) if o.endswith(" " + tail) and o.split(" ")[:1] == head
        ]
        if len(hits) == 1:
            return hits[0]
    for want in map(_norm, wordings):
        hits = [i for i, o in enumerate(options) if o.startswith(want + " ")]
        if len(hits) == 1:
            return hits[0]
    return None


def _names(texts: list[str]) -> list[str]:
    """An option's name: its first line (a school's result also shows its country and site)."""
    return [t.split("\n")[0] for t in texts]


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

    def new_questions(self, known: Collection[str]) -> list[LiveQuestion]:
        found: list[dict[str, Any]] = self._page.evaluate(_LIVE_QUESTIONS)
        found += self._page.evaluate(_LEVER_LIVE)
        return [
            LiveQuestion(
                str(f["key"]),
                str(f["label"]),
                bool(f["required"]),
                f["control"],
                tuple(str(o) for o in f["options"]),
            )
            for f in found
            if f["key"] not in known and f["label"]
        ]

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
            if (box.get_attribute("value") or "").strip().lower() == plan.value.strip().lower():
                box.check()
                return
        raise LookupError("no such option")

    def _tick(self, plan: PlanField) -> None:
        """Exactly the wanted boxes of a checkbox group ticked, the others not."""
        wanted = {v.strip().lower() for v in plan.value.split("\n") if v.strip()}
        group = self._boxes(plan)
        found = set()
        for i in range(group.count()):
            box = group.nth(i)
            if box.get_attribute("type") not in ("checkbox", "radio"):
                continue  # (Lever's pronouns also have a free-text box under the same name)
            value = (box.get_attribute("value") or "").strip().lower()  # ("She/Her" is "She/her")
            box.set_checked(value in wanted)
            if value in wanted:
                found.add(value)
        if found != wanted:
            raise LookupError("no such option")

    def _autocomplete(self, plan: PlanField) -> None:
        """Type like a person (key presses start the box's search), then pick the suggestion
        that names the place; a box that offers nothing is a failure, not a guess. Some boxes
        find nothing for the whole "City, State, Country" but plenty for "City, State" or the
        city: shorter and shorter is tried, and the suggestion that also names the state wins."""
        # (Chrome slows the timers of a tab in the background, and a place box searches on a
        # timer after the typing stops: in a batch the suggestions came too late to be seen)
        self._page.bring_to_front()
        box = self._page.locator(plan.selector).first
        parts = [p.strip() for p in plan.value.split(",") if p.strip()]
        queries = [plan.value, *(", ".join(parts[:n]) for n in range(len(parts) - 1, 0, -1))]
        items = self._page.locator(plan.suggestions)
        for query in dict.fromkeys(queries):
            box.click()
            box.fill("")
            box.press_sequentially(query, delay=90)
            try:
                items.first.wait_for(state="visible", timeout=SUGGEST_WAIT_MS)
            except PlaywrightTimeoutError:
                continue
            break
        else:
            raise PlaywrightTimeoutError("no suggestions for the place")
        city = parts[0].lower() if parts else ""
        state = parts[1].lower() if len(parts) > 1 else ""
        # (the list is drawn as the letters arrive: the first suggestion to show is not the list -
        # read again until the place I mean is in it, never take whatever is on top)
        wanted = None
        for _ in range(SUGGEST_READS):
            texts = items.all_inner_texts()
            mine = [i for i, t in enumerate(texts) if t.strip().lower().startswith(city)]
            wanted = next((i for i in mine if state and state in texts[i].lower()), None)
            if wanted is not None or (mine and not state):
                wanted = wanted if wanted is not None else mine[0]
                break
            self._page.wait_for_timeout(SUGGEST_SETTLE_MS)
        else:
            if not mine:
                raise PlaywrightTimeoutError("the place is not among the suggestions")
            wanted = mine[0]
        items.nth(wanted).click()
        self._await_value(box, texts[wanted].split("\n")[0])

    def _option_selector(self, plan: PlanField) -> str:
        return plan.suggestions or OPTION  # `suggestions`: another page's option elements

    def _open_combobox(self, plan: PlanField) -> Locator:
        box = self._page.locator(plan.selector).first
        toggle = box.locator("xpath=following-sibling::button")
        if plan.suggestions and not plan.search and toggle.count():
            toggle.click()  # Ashby's list opens from its arrow, not from a click in the box
        else:
            box.click()
        typed = plan.search
        if typed:  # options that come from a search: type like a person, then wait
            box.press_sequentially(typed, delay=60)
        options = self._option_selector(plan)
        # a plain dropdown shows "No options" until its list arrives, so only a search - whose
        # answer can truly be "nothing" - may end on the notice
        try:
            self._page.locator(f"{options}, {NO_OPTIONS}" if typed else options).first.wait_for(
                state="visible", timeout=TIMEOUT_MS
            )
        except PlaywrightTimeoutError:
            if not (typed and plan.suggestions):
                raise  # (Ashby shows nothing at all for a search with no results)
        if typed and plan.suggestions:
            self._page.wait_for_timeout(SEARCH_SETTLE_MS)
        if typed and self._page.locator(options).count() == 0:
            self._page.wait_for_timeout(SEARCH_GRACE_MS)  # results may still be on their way
        return box

    def _search_again(self, plan: PlanField, box: Locator, text: str) -> list[str]:
        """Clear the box, search for `text`, and say what options came up (none: an empty list)."""
        box.press("ControlOrMeta+a")
        box.press("Backspace")
        box.press_sequentially(text, delay=60)
        options = self._page.locator(self._option_selector(plan))
        try:  # the notice of the last search may still be up: wait for real options
            options.first.wait_for(state="visible", timeout=SEARCH_RETRY_MS)
        except PlaywrightTimeoutError:
            return []
        if plan.suggestions:
            self._page.wait_for_timeout(SEARCH_SETTLE_MS)
        return _names(options.all_inner_texts())

    def _combobox(self, plan: PlanField) -> None:
        """Open the dropdown, pick the option that says the answer, never a near miss. A search
        that turns up nothing is tried again with each of the plan's other names (`searches`),
        and last with its `fallback` ("Other")."""
        wanted = [plan.value, *plan.alternatives]
        box = self._open_combobox(plan)
        items = self._page.locator(self._option_selector(plan))
        found = pick_option(_names(items.all_inner_texts()), wanted)
        for text in (*plan.searches, plan.fallback):
            if found is not None or not text:
                continue
            texts = self._search_again(plan, box, text)
            found = pick_option(
                texts, [plan.fallback, *wanted] if text == plan.fallback else wanted
            )
        if found is None:
            box.press("Escape")
            raise LookupError("no such option")
        name = _names(items.all_inner_texts())[found]
        items.nth(found).click()
        if plan.suggestions:
            self._await_value(box, name)

    def _await_value(self, box: Locator, shown: str) -> None:
        """Wait (a moment) for a box to show what was picked: some pages write it a beat after
        the click, and a read at once would see the search text instead."""
        for _ in range(SETTLE_TRIES):
            if box.input_value().strip() == shown.strip():
                return
            self._page.wait_for_timeout(100)

    # -- Ashby's answers: the control is whatever the question turned out to be --------------

    def _pick(self, plan: PlanField) -> None:
        """One answer: Yes / No buttons, a dropdown, or radio buttons - found in the question's
        own block. The option is the one that says the answer, never a near miss."""
        block = self._page.locator(plan.selector).first
        wanted = [plan.value, *plan.alternatives]
        if block.locator(ASHBY_YESNO).count():
            buttons = block.locator(f"{ASHBY_YESNO} button")
            found = pick_option(buttons.all_inner_texts(), wanted)
            if found is None:
                raise LookupError("no such option")
            buttons.nth(found).click()
        elif block.locator(ASHBY_COMBO).count():
            self._combobox(
                replace(
                    plan,
                    kind="combobox",
                    selector=f"{plan.selector} {ASHBY_COMBO}",
                    suggestions=ASHBY_OPTION,
                )
            )
        else:
            labels = block.locator(f"label:not({ASHBY_TITLE})")
            found = pick_option(labels.all_inner_texts(), wanted)
            if found is None:
                raise LookupError("no such option")
            labels.nth(found).click()

    def _picks(self, plan: PlanField) -> None:
        """Exactly the wanted boxes of a group of ticks, the others not."""
        block = self._page.locator(plan.selector).first
        wanted = [v for v in plan.value.split("\n") if v.strip()]
        boxes = block.locator("input[type=checkbox]")
        names = [self._box_name(boxes.nth(i)) for i in range(boxes.count())]
        chosen = {pick_option(names, [w]) for w in wanted}
        if None in chosen:
            raise LookupError("no such option")
        for i in range(boxes.count()):
            if boxes.nth(i).is_checked() != (i in chosen):
                boxes.nth(i).evaluate(
                    "el => (el.labels && el.labels[0] ? el.labels[0] : el).click()"
                )

    @staticmethod
    def _box_name(box: Locator) -> str:
        return str(
            box.evaluate("el => (el.labels && el.labels[0] ? el.labels[0].innerText : el.name)")
        )

    def _read_pick(self, plan: PlanField) -> str | None:
        block = self._page.locator(plan.selector).first
        if block.count() == 0:
            return None
        if block.locator(ASHBY_YESNO).count():
            pressed = block.locator(f"{ASHBY_YESNO} button[aria-pressed=true]")
            return pressed.first.inner_text().strip() if pressed.count() else ""
        if block.locator(ASHBY_COMBO).count():
            return block.locator(ASHBY_COMBO).first.input_value()
        checked = block.locator("input:checked")
        return self._box_name(checked.first).strip() if checked.count() else ""

    def _is_group(self, plan: PlanField) -> bool:
        """Is the question's element a fieldset of ticks (Greenhouse draws some multi-selects
        that way) rather than a dropdown?"""
        box = self._page.locator(plan.selector).first
        return box.count() > 0 and str(box.evaluate("el => el.tagName")) == "FIELDSET"

    def _read_picks(self, plan: PlanField) -> str | None:
        block = self._page.locator(plan.selector).first
        if block.count() == 0:
            return None
        boxes = block.locator("input[type=checkbox]:checked")
        return "\n".join(self._box_name(boxes.nth(i)).strip() for i in range(boxes.count()))

    def _type_date(self, plan: PlanField) -> None:
        """Type the date like a person and leave the box (Tab, never Enter: Enter would submit)."""
        box = self._page.locator(plan.selector).first
        box.click()
        box.press("ControlOrMeta+a")
        box.press_sequentially(plan.value, delay=40)
        box.press("Tab")

    def _comboboxes(self, plan: PlanField) -> None:
        """Several options of a multi-select dropdown, one after the other."""
        for value in (v for v in plan.value.split("\n") if v.strip()):
            box = self._open_combobox(plan)
            items = self._page.locator(OPTION)
            found = pick_option(_names(items.all_inner_texts()), [value])
            if found is None:
                box.press("Escape")
                raise LookupError("no such option")
            items.nth(found).click()
        self._page.locator(plan.selector).first.press("Escape")

    def present(self, plan: PlanField) -> bool:
        """On the page - or, for a repeatable entry, one "add another" can make."""
        if self._page.locator(plan.selector).count() > 0:
            return True
        if not plan.reveal or self._page.locator(plan.reveal).count() == 0:
            return False
        return not plan.base or self._page.locator(plan.base).count() > 0

    def _reveal(self, plan: PlanField) -> None:
        """Press the section's "add another" until this entry exists (one press per entry)."""
        field = self._page.locator(plan.selector)
        for _ in range(MAX_ENTRIES):
            if not plan.reveal or field.count() > 0:
                return
            self._page.locator(plan.reveal).first.click()
            self._page.wait_for_timeout(300)
        if field.count() == 0:
            raise LookupError("no such entry")

    def fill(self, plan: PlanField) -> None:
        self._reveal(plan)
        if plan.kind == "pick":
            return self._pick(plan)
        if plan.kind == "picks":
            return self._picks(plan)
        if plan.kind == "date":
            return self._type_date(plan)
        if plan.kind == "combobox":
            return self._combobox(plan)
        if plan.kind == "comboboxes":
            # a multi-select the page draws as a group of ticks (a fieldset), not a dropdown
            return self._picks(plan) if self._is_group(plan) else self._comboboxes(plan)
        if plan.kind == "autocomplete":
            return self._autocomplete(plan)
        if plan.kind == "choice":
            return self._choose(plan)
        if plan.kind == "choices":
            return self._tick(plan)
        loc = self._page.locator(plan.selector).first
        if plan.kind == "text" and loc.get_attribute("role") == "combobox":
            # a "text" question that is really a place search (a form stored before the marker)
            return self._autocomplete(replace(plan, suggestions=ASHBY_OPTION))
        if plan.kind == "text" and loc.evaluate("el => el.tagName") == "SELECT":
            return self._select_by_wording(loc, plan)
        if plan.kind in ("text", "textarea", "phone"):
            if plan.kind != "phone":  # (a phone box counts its own way, and is read by digits)
                room = loc.get_attribute("maxlength") or ""
                if room.isdigit() and len(plan.value) > int(room):
                    raise ValueTooLong(int(room))
            loc.fill(plan.value)
            if plan.kind == "phone":
                self._decline_texts(loc)
        elif plan.kind == "select":
            try:
                loc.select_option(label=plan.value)
            except Exception:  # not a visible label: try the option's value
                loc.select_option(value=plan.value)
        elif plan.kind == "checkbox":
            loc.set_checked(plan.value.lower() == "true")
        else:  # file
            loc.set_input_files(plan.value)

    def _select_by_wording(self, loc: Locator, plan: PlanField) -> None:
        """A question stored as text that the page draws as a list (Lever's university picker:
        a hidden <select> under a search widget): the option that says one of the wordings,
        best first - a campus only when the wording names it - set and announced as changed."""
        texts = [str(t) for t in loc.evaluate("el => [...el.options].map(o => o.text)")]
        found = pick_option(texts, [plan.value, *plan.alternatives])
        if found is None:
            raise LookupError("no such option")
        loc.evaluate(
            "(el, i) => { el.selectedIndex = i;"
            " el.dispatchEvent(new Event('change', {bubbles: true})); }",
            found,
        )

    def _decline_texts(self, box: Locator) -> None:
        """Some phone questions carry a text-message consent (radios in the same block): "no"
        (what I said, 2026-12-03: texts and calls are no)."""
        entry = box.locator("xpath=ancestor::*[@data-field-path][1]")
        if entry.count() == 0:
            return
        for label in entry.locator("label").all():
            if re.match(r"\s*no\b.*(consent|text|sms)", label.inner_text(), re.I):
                label.click()
                return

    def read_back(self, plan: PlanField) -> str | None:
        if plan.kind == "pick":
            return self._read_pick(plan)
        if plan.kind == "picks":
            return self._read_picks(plan)
        if plan.kind in ("choice", "choices"):
            return self._read_choice(plan)
        if plan.kind == "comboboxes" and self._is_group(plan):
            return self._read_picks(plan)
        if plan.kind in ("combobox", "comboboxes"):
            box = self._page.locator(plan.selector).first
            if box.count() == 0:
                return None
            if plan.kind == "combobox":
                if plan.suggestions:  # Ashby: the box itself shows the choice
                    return box.input_value()
                return str(box.evaluate(_COMBO_SINGLE))
            return "\n".join(str(t) for t in box.evaluate(_COMBO_MULTI))
        loc = self._page.locator(plan.selector).first
        if plan.kind == "file":
            return self._read_file(loc, plan)
        if loc.count() == 0:
            return None
        if plan.kind == "text" and loc.evaluate("el => el.tagName") == "SELECT":
            return str(loc.evaluate("el => el.options[el.selectedIndex]?.text ?? ''"))
        if plan.kind == "autocomplete":
            return str(loc.evaluate(_PICKED_PLACE))
        if plan.kind in ("text", "textarea", "phone", "date"):
            return loc.input_value()
        if plan.kind == "select":
            return str(loc.evaluate("el => el.options[el.selectedIndex]?.text ?? ''"))
        if plan.kind == "checkbox":
            return "true" if loc.is_checked() else "false"
        return None

    def _read_file(self, loc: Locator, plan: PlanField) -> str | None:
        """The attached file's name: from the input, or - where the page swaps the input for a
        chip showing the name once the upload lands (Greenhouse) - from that chip."""
        if loc.count():
            name = loc.evaluate("el => el.files && el.files[0] ? el.files[0].name : ''")
            if name:
                return str(name)
        chips = self._page.locator(FILE_CHIP)
        names = [chips.nth(i).inner_text().strip() for i in range(chips.count())]
        # a form shows one chip per attached file (the resume's, the cover letter's): this
        # field's is the one named like the file it was given
        mine = next((n for n in names if n == Path(plan.value).name), None)
        return mine  # never another file's chip: if its own name is not there yet, not found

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
            if group.nth(i).get_attribute("type") in ("checkbox", "radio")
            and group.nth(i).is_checked()
        ]
        if plan.kind == "choice":
            return ticked[0] if ticked else None
        return "\n".join(ticked)

    def signals(self) -> PageSignals:
        """The title, the start of the visible text and every frame with whether it is on
        screen - what `app.applying.detect` needs. Only looks; nothing is clicked."""
        text = self._page.evaluate(_VISIBLE_TEXT, TEXT_CHARS)
        frames = tuple(
            FrameInfo(frame.url, _on_screen(frame))
            for frame in self._page.frames
            if frame != self._page.main_frame
        )
        success = bool(self._page.evaluate(_ASHBY_SUCCESS))
        return PageSignals(self._page.url, self._page.title(), str(text), frames, success)

    def bring_to_front(self) -> None:
        """Select this tab and lift Chrome's window above whatever else is open."""
        self._page.bring_to_front()
        if self._port is not None:
            raise_chrome(self._port)

    def mark(self, tag: str) -> None:
        self._page.evaluate("t => { window.name = t }", tag)

    def submit(self) -> None:
        # by role and accessible name first: Ashby's button keeps its words in an inner <span>
        # (and an icon), which the page-text selector does not see
        button = self._page.get_by_role("button", name=SUBMIT_NAME)
        if button.count() != 1:
            button = self._page.locator(SUBMIT_BUTTON)
        if button.count() != 1:  # none, or several: not a button to guess between
            raise LookupError(f"{button.count()} submit buttons")
        button.first.click()

    def code_boxes(self) -> int:
        return self._page.locator(CODE_BOX).count()

    def enter_code(self, code: str) -> bool:
        boxes = self._page.locator(CODE_BOX)
        if boxes.count() != len(code):
            return False
        for i, char in enumerate(code):
            boxes.nth(i).fill(char)
        return "".join(boxes.nth(i).input_value() for i in range(len(code))) == code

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
        return PlaywrightFormPage(self._context().new_page(), self._port)

    def mailbox(self) -> GmailMailbox:
        """The Gmail tab, for the emailed security code (nothing is opened until it is used)."""
        return GmailMailbox(self._context)

    def workday_mailbox(self, newer_than: str = "1d", max_rows: int = 10) -> GmailMailbox:
        """The same Gmail tab, for Workday's verification link and its receipts for an
        application: Workday's own sender only."""
        return GmailMailbox(
            self._context, senders=WORKDAY_SENDERS, newer_than=newer_than, max_rows=max_rows
        )

    def receipt_mailbox(self, newer_than: str = "1d", max_rows: int = 30) -> GmailMailbox:
        """The same Gmail tab, for the employer's receipt of a Workday application: only
        Workday's system mail (from any domain), only the subject line - this mailbox lists, it
        never opens a message."""
        return GmailMailbox(
            self._context,
            newer_than=newer_than,
            max_rows=max_rows,
            query=RECEIPT_QUERY,
            accept=receipt_sender,
        )

    def workday_session(self) -> PlaywrightWorkdaySession:
        """A new tab for one employer's Workday apply flow."""
        from app.browser.workday import PlaywrightWorkdaySession  # (it imports this module)

        return PlaywrightWorkdaySession(self._context().new_page(), self._port)

    def workday_wizard(self) -> PlaywrightWorkdayWizard:
        """A new tab for one employer's Workday application (account steps and the wizard)."""
        from app.browser.workday_wizard import PlaywrightWorkdayWizard

        return PlaywrightWorkdayWizard(self._context().new_page(), self._port)

    def _context(self) -> BrowserContext:
        return self._browser.contexts[0] if self._browser.contexts else self._browser.new_context()

    def tabs(self) -> list[tuple[str, FormPage]]:
        found: list[tuple[str, FormPage]] = []
        for context in self._browser.contexts:
            for page in context.pages:
                try:
                    name = str(page.evaluate("window.name"))
                except Exception:  # a tab that is gone or still loading: not one of ours to read
                    continue
                if name.startswith(TAG_PREFIX):
                    found.append((name, PlaywrightFormPage(page, self._port)))
        return found

    def untagged_tabs(self) -> list[FormPage]:
        found: list[FormPage] = []
        for context in self._browser.contexts:
            for page in context.pages:
                try:
                    name = str(page.evaluate("window.name"))
                except Exception:  # a tab that is gone or still loading
                    continue
                if "myworkdayjobs.com" in page.url and not name.startswith(TAG_PREFIX):
                    found.append(PlaywrightFormPage(page, self._port))
        return found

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

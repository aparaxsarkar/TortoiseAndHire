"""The browser adapter for the apply worker (roadmap 3.1, 3.2): a dedicated Chrome over CDP.

`chrome.py` launches (or finds) Chrome with its own profile and a debugging port;
`playwright_browser.py` attaches Playwright to it and implements `app.applying`'s `Browser`
and `FormPage`; `notify.py` raises a macOS notification. No database, no business rules -
like `app/sources/`, this only talks to the outside. ADR-0014 limits: a visible, ordinary
Chrome, my own connection - no stealth flags, no `navigator.webdriver` patching, no
fingerprint changes, no CAPTCHA handling (a human check is only *noticed*, via
`FormPage.signals` - never touched).
"""

from app.browser.chrome import ChromeError, ChromeLauncher, find_chrome
from app.browser.notify import MacNotifier
from app.browser.playwright_browser import PlaywrightBrowser

__all__ = ["ChromeError", "ChromeLauncher", "MacNotifier", "PlaywrightBrowser", "find_chrome"]

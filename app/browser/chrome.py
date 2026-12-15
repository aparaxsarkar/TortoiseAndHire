"""Start (or find) the dedicated browser the apply worker drives (roadmap 3.1).

It is **Chrome for Testing** (the Chromium build Playwright installs with `playwright install
chromium`) - a separate app from my everyday Google Chrome, with its own name, icon, process
and Keychain entry, so the two never share anything and the worker never touches my browser. It
is started visible, with its own `--user-data-dir` and a remote-debugging port on 127.0.0.1
(nothing is exposed to the network). Sign-ins made in it persist in that profile folder.
Nothing is added to hide that it is automated: no stealth flags (ADR-0014). `headless` exists
for tests only.

Any program on this laptop can drive a browser that has a debugging port open, which is why
the profile is a dedicated one and the port is the loopback address only.
"""

from __future__ import annotations

import contextlib
import subprocess
import time
from pathlib import Path

import httpx

PLAYWRIGHT_CACHE = Path.home() / "Library" / "Caches" / "ms-playwright"
TESTING_BINARY = (
    "chrome-mac*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
)
INSTALL_HINT = "run: playwright install chromium"
DEFAULT_PORT = 9333


class ChromeError(RuntimeError):
    """Chrome isn't installed, or didn't come up."""


def _revision(folder: Path) -> int:
    tail = folder.name.rpartition("-")[2]
    return int(tail) if tail.isdigit() else 0


def chrome_for_testing(cache: Path = PLAYWRIGHT_CACHE) -> str | None:
    """The newest Chrome for Testing that Playwright installed, if any. Never my everyday
    Google Chrome: there is deliberately no fallback to it."""
    folders = sorted(cache.glob("chromium-*"), key=_revision, reverse=True)
    for folder in folders:
        for binary in folder.glob(TESTING_BINARY):
            if binary.is_file():
                return str(binary)
    return None


def find_chrome(candidates: tuple[str, ...] | None = None) -> str | None:
    if candidates is None:
        return chrome_for_testing()
    return next((path for path in candidates if Path(path).is_file()), None)


def app_bundle(binary: str) -> str:
    """The .app folder a macOS executable lives in (what `open -a` wants)."""
    head, found, _ = binary.partition(".app/")
    if not found:
        raise ChromeError(f"not inside an .app bundle: {binary}")
    return head + ".app"


# The first tab: the mail the pipeline reads (Workday's verification and receipts), so there is no
# empty tab in front of it (said 2026-12-15). The mail reader finds its tab by host, not place.
START_PAGE = "https://mail.google.com/mail/u/0/"


class ChromeLauncher:
    def __init__(
        self,
        profile_dir: Path,
        *,
        port: int = DEFAULT_PORT,
        headless: bool = False,
        chrome: str | None = None,
    ) -> None:
        self.profile_dir = profile_dir
        self.port = port
        self.headless = headless
        self._chrome = chrome

    @property
    def endpoint(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def running(self) -> bool:
        """Is a Chrome already answering on the debugging port?"""
        try:
            return httpx.get(f"{self.endpoint}/json/version", timeout=0.5).status_code == 200
        except httpx.HTTPError:
            return False

    def has_window(self) -> bool:
        """Does it have a page open? A Chrome whose windows were all closed keeps running (macOS
        does that) but refuses a debugging connection: "Browser context management is not
        supported"."""
        try:
            targets = httpx.get(f"{self.endpoint}/json", timeout=1.0).json()
        except (httpx.HTTPError, ValueError):
            return False
        return any(t.get("type") == "page" for t in targets)

    def ensure_window(self) -> None:
        """Open the start page (through Chrome's own debugging endpoint) if it has no window."""
        if self.has_window():
            return
        with contextlib.suppress(httpx.HTTPError):
            httpx.put(f"{self.endpoint}/json/new?{START_PAGE}", timeout=3.0)

    def command(self, chrome: str) -> list[str]:
        args = [
            chrome,
            f"--user-data-dir={self.profile_dir}",
            f"--remote-debugging-port={self.port}",
            "--no-first-run",
            "--no-default-browser-check",
            # a scheduled run works while this window is behind others or the screen is off:
            # Chrome would slow its timers, and a place box that searches on a timer then shows
            # its suggestions too late (Lever's "Current location", 2026-12-08). Speed only -
            # nothing here hides that the browser is automated.
            "--disable-background-timer-throttling",
            "--disable-backgrounding-occluded-windows",
            "--disable-renderer-backgrounding",
        ]
        if self.headless:
            args.append("--headless=new")
        return [*args, START_PAGE]

    def start(self, *, timeout: float = 20.0) -> subprocess.Popen[bytes] | None:
        """Launch Chrome unless one already answers; returns the process it started, if any."""
        if self.running():
            self.ensure_window()
            return None
        chrome = self._chrome or find_chrome()
        if chrome is None:
            raise ChromeError(f"Chrome for Testing isn't installed ({INSTALL_HINT})")
        self.profile_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        process = subprocess.Popen(
            self.command(chrome), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.running():
                return process
            if process.poll() is not None:
                raise ChromeError(f"Chrome exited at once (code {process.returncode})")
            time.sleep(0.2)
        process.terminate()
        raise ChromeError(f"Chrome didn't answer on port {self.port} within {timeout:.0f}s")

    def start_background(self, *, timeout: float = 20.0) -> bool:
        """`start`, for an unattended run (3.7): launched with `open -g`, so the window opens
        without taking the focus from whatever I'm doing. True if it started one."""
        if self.running():
            self.ensure_window()
            return False
        chrome = self._chrome or find_chrome()
        if chrome is None:
            raise ChromeError(f"Chrome for Testing isn't installed ({INSTALL_HINT})")
        self.profile_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        args = self.command(chrome)[1:]  # everything after the executable
        opened = subprocess.run(
            ["open", "-g", "-n", "-a", app_bundle(chrome), "--args", *args],
            check=False,
            capture_output=True,
            timeout=30,
        )
        if opened.returncode != 0:
            raise ChromeError(f"open failed (code {opened.returncode})")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.running():
                return True
            time.sleep(0.2)
        raise ChromeError(f"the browser didn't answer on port {self.port} within {timeout:.0f}s")

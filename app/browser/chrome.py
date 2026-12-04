"""Start (or find) the dedicated Chrome the apply worker drives (roadmap 3.1).

It is an ordinary, visible Chrome started with its own `--user-data-dir` (never my everyday
profile) and a remote-debugging port on 127.0.0.1 (Chrome's default; nothing is exposed to the
network). Sign-ins made in it persist in that profile folder. Nothing is added to hide that it
is automated: no stealth flags (ADR-0014). `headless` exists for tests only.

Any program on this laptop can drive a browser that has a debugging port open, which is why
the profile is a dedicated one and the port is the loopback address only.
"""

from __future__ import annotations

import contextlib
import subprocess
import time
from pathlib import Path

import httpx

CHROME_PATHS = ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",)
DEFAULT_PORT = 9333


class ChromeError(RuntimeError):
    """Chrome isn't installed, or didn't come up."""


def find_chrome(candidates: tuple[str, ...] = CHROME_PATHS) -> str | None:
    return next((path for path in candidates if Path(path).is_file()), None)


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
        """Open a blank tab (through Chrome's own debugging endpoint) if it has no window."""
        if self.has_window():
            return
        with contextlib.suppress(httpx.HTTPError):
            httpx.put(f"{self.endpoint}/json/new?about:blank", timeout=3.0)

    def command(self, chrome: str) -> list[str]:
        args = [
            chrome,
            f"--user-data-dir={self.profile_dir}",
            f"--remote-debugging-port={self.port}",
            "--no-first-run",
            "--no-default-browser-check",
        ]
        if self.headless:
            args.append("--headless=new")
        return [*args, "about:blank"]

    def start(self, *, timeout: float = 20.0) -> subprocess.Popen[bytes] | None:
        """Launch Chrome unless one already answers; returns the process it started, if any."""
        if self.running():
            self.ensure_window()
            return None
        chrome = self._chrome or find_chrome()
        if chrome is None:
            raise ChromeError("Google Chrome isn't installed where expected")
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

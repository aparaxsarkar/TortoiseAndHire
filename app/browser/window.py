"""Bring the dedicated Chrome's window to the front (roadmap 3.2 follow-up).

`Page.bringToFront` only selects the tab inside Chrome; it does not lift Chrome above
whatever else is on screen. When a human check is waiting for me, the window itself has to
come forward, so this finds the browser that owns the debugging port (never my everyday
Google Chrome, which may also be running: the dedicated one is Chrome for Testing) and asks
macOS to make that process frontmost.

The process id goes into the AppleScript as an *argument*, like `notify.py`. The first call
makes macOS ask whether the terminal may control "System Events"; that is a one-time yes.
Best effort: any failure just means the window doesn't pop up, and the banner still shows.
"""

from __future__ import annotations

import subprocess

_SCRIPT = (
    "on run argv",
    'tell application "System Events" to set frontmost of '
    "(first process whose unix id is (item 1 of argv as integer)) to true",
    "end run",
)


def chrome_pid(port: int) -> int | None:
    """The main process of the Chrome started with this debugging port, if one is running."""
    found = subprocess.run(
        ["pgrep", "-f", f"remote-debugging-port={port}"],
        check=False,
        capture_output=True,
        text=True,
        timeout=5,
    )
    pids = [int(p) for p in found.stdout.split()]
    for pid in sorted(pids):  # the browser process is the oldest; helpers carry --type=
        cmdline = subprocess.run(
            ["ps", "-o", "command=", "-p", str(pid)],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout
        if "--type=" not in cmdline and "Google Chrome" in cmdline:
            return pid
    return None


def command(pid: int) -> list[str]:
    argv = ["osascript"]
    for line in _SCRIPT:
        argv += ["-e", line]
    return [*argv, "--", str(pid)]


def raise_chrome(port: int) -> bool:
    """Make the dedicated Chrome the frontmost app; False when it couldn't be done."""
    pid = chrome_pid(port)
    if pid is None:
        return False
    done = subprocess.run(command(pid), check=False, capture_output=True, timeout=10)
    return done.returncode == 0

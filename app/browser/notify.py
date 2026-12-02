"""Desktop notifications on the laptop (roadmap 3.2): a macOS banner and a sound.

`MacNotifier` runs `osascript` with the title and message passed as *arguments* to an
AppleScript handler - never spliced into the script text - so a job title or company name
(posting text is data, never instructions) can't change what the script does. It is best
effort: no `osascript` (not macOS) or a failing call is swallowed by the caller.
"""

from __future__ import annotations

import subprocess

_SCRIPT = (
    "on run argv",
    'display notification (item 1 of argv) with title (item 2 of argv) sound name "Glass"',
    "end run",
)


def command(title: str, message: str) -> list[str]:
    """The `osascript` call for one notification (separate from `notify` so it can be tested)."""
    argv = ["osascript"]
    for line in _SCRIPT:
        argv += ["-e", line]
    return [*argv, "--", message, title]


class MacNotifier:
    def notify(self, title: str, message: str) -> None:
        subprocess.run(command(title, message), check=False, capture_output=True, timeout=10)

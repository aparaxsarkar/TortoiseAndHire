"""The macOS notification command (roadmap 3.2): text goes in as arguments, never as script."""

from __future__ import annotations

import subprocess

import pytest

from app.browser.notify import MacNotifier, command


def test_title_and_message_are_arguments_not_part_of_the_script() -> None:
    nasty = 'Acme "Q" \\ ; do shell script "id"'
    argv = command("Human check", nasty)
    script = [argv[i + 1] for i, a in enumerate(argv) if a == "-e"]
    assert not any(nasty in line for line in script)  # not spliced into any script line
    assert argv[-3:] == ["--", nasty, "Human check"]
    assert argv[0] == "osascript"


def test_notify_runs_the_command_without_raising_on_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[list[str]] = []

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 1, b"", b"")  # osascript failed: no exception

    monkeypatch.setattr(subprocess, "run", fake_run)
    MacNotifier().notify("t", "m")
    assert seen == [command("t", "m")]

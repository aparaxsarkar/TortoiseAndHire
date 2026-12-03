"""Raising the dedicated Chrome's window (roadmap 3.2 follow-up): which process, and the call."""

from __future__ import annotations

import subprocess

import pytest

from app.browser import window


def _fake(outputs: dict[str, str], code: int = 0, seen: list[list[str]] | None = None):  # type: ignore[no-untyped-def]
    def run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        if seen is not None:
            seen.append(cmd)
        return subprocess.CompletedProcess(cmd, code, outputs.get(cmd[0], ""), "")

    return run


def test_the_pid_is_an_argument_not_part_of_the_script() -> None:
    argv = window.command(4242)
    script = [argv[i + 1] for i, a in enumerate(argv) if a == "-e"]
    assert not any("4242" in line for line in script)
    assert argv[-2:] == ["--", "4242"]


def test_the_main_chrome_process_is_picked_not_its_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    def run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        if cmd[0] == "pgrep":
            return subprocess.CompletedProcess(cmd, 0, "300\n100\n200\n", "")
        pid = cmd[-1]
        line = {
            "100": "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome --remote-debugging-port=9333",  # noqa: E501
            "200": "Google Chrome Helper --type=renderer --remote-debugging-port=9333",
            "300": "Google Chrome Helper --type=gpu-process --remote-debugging-port=9333",
        }[pid]
        return subprocess.CompletedProcess(cmd, 0, line, "")

    monkeypatch.setattr(subprocess, "run", run)
    assert window.chrome_pid(9333) == 100


def test_no_chrome_on_that_port_means_nothing_to_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", _fake({}, code=1, seen=seen))
    assert window.raise_chrome(9333) is False
    assert all(c[0] != "osascript" for c in seen)


def test_raising_reports_whether_macos_did_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(window, "chrome_pid", lambda port: 100)
    seen: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", _fake({}, code=0, seen=seen))
    assert window.raise_chrome(9333) is True
    assert seen == [window.command(100)]
    monkeypatch.setattr(subprocess, "run", _fake({}, code=1))
    assert window.raise_chrome(9333) is False

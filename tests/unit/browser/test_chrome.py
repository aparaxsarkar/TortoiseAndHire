"""Starting the dedicated Chrome (roadmap 3.1): its command line, and that nothing hides it."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from app.browser import ChromeError, ChromeLauncher, find_chrome
from app.browser.chrome import START_PAGE, TESTING_BINARY, app_bundle, chrome_for_testing

# Flags that make an automated browser look like a person's: ADR-0014 forbids every one.
STEALTH = (
    "automation", "webdriver", "disable-blink-features", "user-agent", "disable-infobars",
    "enable-automation", "disable-features=Isolat", "incognito", "proxy",
)  # fmt: skip


def _launcher(tmp_path: Path, **kw: Any) -> ChromeLauncher:
    return ChromeLauncher(tmp_path / "profile", port=9444, chrome="/fake/chrome", **kw)


def test_the_command_uses_its_own_profile_and_a_loopback_debugging_port(tmp_path: Path) -> None:
    command = _launcher(tmp_path).command("/fake/chrome")
    assert command[0] == "/fake/chrome" and command[-1] == START_PAGE
    assert f"--user-data-dir={tmp_path / 'profile'}" in command
    assert "--remote-debugging-port=9444" in command
    assert not any(a.startswith("--remote-debugging-address") for a in command)  # loopback default
    assert "--headless=new" not in command  # visible by default


def test_nothing_in_the_command_hides_that_it_is_automated(tmp_path: Path) -> None:
    for headless in (False, True):
        command = " ".join(_launcher(tmp_path, headless=headless).command("/fake/chrome"))
        assert not [flag for flag in STEALTH if flag in command.lower()], command
    assert "--headless=new" in _launcher(tmp_path, headless=True).command("/c")  # tests only


def test_chrome_is_found_only_where_it_is() -> None:
    assert find_chrome(("/nope/chrome", "/also/nope")) is None
    assert find_chrome((__file__,)) == __file__


def _install(cache: Path, revision: int) -> Path:
    binary = (
        cache / f"chromium-{revision}" / TESTING_BINARY.replace("chrome-mac*", "chrome-mac-arm64")
    )
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"")
    return binary


def test_the_dedicated_browser_is_the_newest_chrome_for_testing_never_my_google_chrome(
    tmp_path: Path,
) -> None:
    assert chrome_for_testing(tmp_path / "empty") is None  # nothing installed: no fallback
    _install(tmp_path, 999)
    newest = _install(tmp_path, 1255)
    (tmp_path / "chromium_headless_shell-1300").mkdir()  # not the browser itself
    assert chrome_for_testing(tmp_path) == str(newest)  # 1255 beats 999 numerically
    assert "Google Chrome for Testing.app" in str(newest)


@respx.mock
def test_a_chrome_already_answering_is_left_alone(tmp_path: Path) -> None:
    respx.get("http://127.0.0.1:9444/json/version").mock(return_value=httpx.Response(200, json={}))
    respx.get("http://127.0.0.1:9444/json").mock(
        return_value=httpx.Response(200, json=[{"type": "page"}])
    )
    launcher = _launcher(tmp_path)
    assert launcher.running() and launcher.start() is None
    assert launcher.endpoint == "http://127.0.0.1:9444"
    assert not (tmp_path / "profile").exists()  # nothing was created


@respx.mock
def test_a_running_chrome_with_no_window_gets_the_start_page(tmp_path: Path) -> None:
    # all windows closed: Chrome lives on but refuses a debugging connection until one opens
    respx.get("http://127.0.0.1:9444/json/version").mock(return_value=httpx.Response(200, json={}))
    respx.get("http://127.0.0.1:9444/json").mock(
        return_value=httpx.Response(200, json=[{"type": "browser_ui"}])
    )
    opened = respx.put(f"http://127.0.0.1:9444/json/new?{START_PAGE}").mock(
        return_value=httpx.Response(200, json={})
    )
    assert _launcher(tmp_path).start() is None
    assert opened.called


@respx.mock
def test_nothing_answering_means_not_running(tmp_path: Path) -> None:
    respx.get("http://127.0.0.1:9444/json/version").mock(side_effect=httpx.ConnectError("no"))
    assert not _launcher(tmp_path).running()
    respx.get("http://127.0.0.1:9444/json/version").mock(return_value=httpx.Response(500))
    assert not _launcher(tmp_path).running()


class _Process:
    def __init__(self, exits_with: int | None = None) -> None:
        self.exits_with = exits_with
        self.returncode = exits_with
        self.terminated = False

    def poll(self) -> int | None:
        return self.exits_with

    def terminate(self) -> None:
        self.terminated = True


def test_start_launches_chrome_with_a_private_profile_and_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[list[str]] = []
    process = _Process()

    def popen(command: list[str], **_: Any) -> _Process:
        started.append(command)
        return process

    monkeypatch.setattr(subprocess, "Popen", popen)
    answers = iter([False, False, True])  # not up, still starting, up
    launcher = _launcher(tmp_path)
    monkeypatch.setattr(ChromeLauncher, "running", lambda self: next(answers))
    assert launcher.start(timeout=5) is process
    assert started and started[0][0] == "/fake/chrome"
    profile = tmp_path / "profile"
    assert profile.is_dir() and (profile.stat().st_mode & 0o777) == 0o700  # private


def test_chrome_that_exits_or_never_answers_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ChromeLauncher, "running", lambda self: False)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: _Process(exits_with=1))
    with pytest.raises(ChromeError, match="exited at once"):
        _launcher(tmp_path).start(timeout=2)
    silent = _Process()
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: silent)
    with pytest.raises(ChromeError, match="didn't answer"):
        _launcher(tmp_path).start(timeout=0.3)
    assert silent.terminated
    monkeypatch.setattr("app.browser.chrome.find_chrome", lambda: None)
    with pytest.raises(ChromeError, match="isn't installed"):
        ChromeLauncher(tmp_path / "p2").start()


def test_an_app_bundle_is_found_from_its_executable() -> None:
    binary = "/x/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
    assert app_bundle(binary) == "/x/Google Chrome for Testing.app"
    with pytest.raises(ChromeError):
        app_bundle("/usr/bin/chrome")


def test_a_background_start_opens_the_app_without_focus_and_waits_for_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binary = tmp_path / "Chrome.app" / "Contents" / "MacOS" / "Chrome"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"")
    launched: list[list[str]] = []

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        launched.append(command)
        return subprocess.CompletedProcess(command, 0)

    answers = iter([False, False, True])  # nothing running, then the browser comes up
    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(ChromeLauncher, "running", lambda self: next(answers))
    launcher = ChromeLauncher(tmp_path / "profile", chrome=str(binary))
    assert launcher.start_background(timeout=5) is True
    [command] = launched
    assert command[:5] == ["open", "-g", "-n", "-a", str(tmp_path / "Chrome.app")]
    assert "--args" in command and f"--user-data-dir={tmp_path / 'profile'}" in command
    assert not [flag for flag in STEALTH if flag in " ".join(command).lower()]


def test_a_background_start_leaves_a_running_browser_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ChromeLauncher, "running", lambda self: True)
    monkeypatch.setattr(ChromeLauncher, "ensure_window", lambda self: None)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("must not launch"))
    assert ChromeLauncher(tmp_path / "p").start_background() is False


def test_a_window_behind_others_is_not_slowed_down() -> None:
    # a scheduled run fills forms while the window is hidden: Chrome's timer throttling made
    # Lever's place suggestions arrive too late (2026-12-08)
    from pathlib import Path

    from app.browser.chrome import ChromeLauncher

    args = ChromeLauncher(Path("/tmp/profile")).command("chrome")
    for flag in (
        "--disable-background-timer-throttling",
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
    ):
        assert flag in args

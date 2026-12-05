from __future__ import annotations

import os
import plistlib
from pathlib import Path

import pytest

from scripts.schedule import (
    APPLY_LABEL,
    APPLY_WRAPPER,
    CHECK_LABEL,
    DEFAULT_EVERY,
    DEFAULT_HOURS,
    DOCKER_APP_BIN,
    INTERVAL_SECONDS,
    LABEL,
    WRAPPER,
    agent_path,
    log_dir,
    parse_hours,
    render_agent,
    render_apply_agent,
    search_path,
)


def test_the_agent_runs_the_wrapper_every_four_hours_and_at_login(tmp_path: Path) -> None:
    agent = plistlib.loads(
        render_agent(
            wrapper=Path("/repo with space/scripts/scheduled_ingest.sh"),
            venv=Path("/v"),
            logs=tmp_path,
            path="/x:/usr/bin",
        )
    )
    assert agent["Label"] == LABEL
    # one argv element, so a space in the OneDrive path can't split it
    assert agent["ProgramArguments"] == [
        "/bin/bash",
        "/repo with space/scripts/scheduled_ingest.sh",
    ]
    assert agent["StartInterval"] == INTERVAL_SECONDS == 4 * 3600
    assert agent["RunAtLoad"] is True
    assert agent["EnvironmentVariables"] == {
        "PATH": "/x:/usr/bin",
        "TORTOISEANDHIRE_VENV": "/v",
        "TORTOISEANDHIRE_LOG_DIR": str(tmp_path),
    }
    assert agent["StandardErrorPath"] == str(tmp_path / "launchd.log")


def test_search_path_puts_dockers_cli_first_and_has_no_repeats(tmp_path: Path) -> None:
    docker = tmp_path / "docker"
    docker.touch()
    dirs = search_path(str(docker)).split(":")
    assert dirs[0] == str(tmp_path.resolve())
    assert DOCKER_APP_BIN in dirs and "/usr/bin" in dirs
    assert len(dirs) == len(set(dirs))
    assert search_path(None).split(":")[0] == DOCKER_APP_BIN


def test_paths_are_under_the_users_library(tmp_path: Path) -> None:
    assert agent_path(tmp_path) == tmp_path / "Library/LaunchAgents" / f"{LABEL}.plist"
    assert log_dir(tmp_path) == tmp_path / "Library/Logs/TortoiseAndHire"
    assert WRAPPER.name == "scheduled_ingest.sh" and WRAPPER.exists()


def test_hours_become_the_slots_the_apply_worker_starts_at() -> None:
    assert parse_hours("9-21", 3) == [9, 12, 15, 18, 21]
    assert parse_hours("0-23", 4) == [0, 4, 8, 12, 16, 20]  # the default: six runs a day
    assert (DEFAULT_HOURS, DEFAULT_EVERY) == ("0-23", 4)
    assert parse_hours("8-9", 1) == [8, 9]
    assert parse_hours("14", 2) == [14]  # a single hour
    for bad in ("", "x-y", "21-9", "0-24", "-3"):
        with pytest.raises(ValueError):
            parse_hours(bad, 1)
    with pytest.raises(ValueError):
        parse_hours("9-21", 0)


def test_the_apply_agent_runs_at_the_chosen_hours_and_never_at_login(tmp_path: Path) -> None:
    agent = plistlib.loads(
        render_apply_agent(
            wrapper=Path("/repo/scripts/scheduled_apply.sh"),
            venv=Path("/v"),
            logs=tmp_path,
            path="/x",
            hours=[9, 12],
        )
    )
    assert agent["Label"] == APPLY_LABEL != LABEL
    assert agent["ProgramArguments"] == ["/bin/bash", "/repo/scripts/scheduled_apply.sh"]
    assert agent["StartCalendarInterval"] == [
        {"Hour": 9, "Minute": 0},
        {"Hour": 12, "Minute": 0},
    ]
    assert "RunAtLoad" not in agent and "StartInterval" not in agent
    assert agent["StandardOutPath"] == str(tmp_path / "launchd-apply.log")


def test_the_check_agent_runs_once_when_loaded_with_nothing_to_fill(tmp_path: Path) -> None:
    agent = plistlib.loads(
        render_apply_agent(
            wrapper=APPLY_WRAPPER,
            venv=Path("/v"),
            logs=tmp_path,
            path="/x",
            label=CHECK_LABEL,
            arguments=("--check",),
        )
    )
    assert agent["Label"] == CHECK_LABEL
    assert agent["ProgramArguments"][-1] == "--check"
    assert agent["RunAtLoad"] is True and "StartCalendarInterval" not in agent
    assert APPLY_WRAPPER.exists() and os.access(APPLY_WRAPPER, os.X_OK)


def test_run_now_says_so_when_the_agent_was_never_installed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import subprocess

    import scripts.schedule as schedule

    monkeypatch.setattr(
        schedule, "_launchctl", lambda *a, **k: subprocess.CompletedProcess(a, 113, "", "")
    )
    assert schedule.run_now("apply") == 1
    assert "make apply-schedule-install" in capsys.readouterr().out
    assert schedule.run_now("ingest") == 1
    assert "make schedule-install" in capsys.readouterr().out

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.schedule import (
    APPLY_LABEL,
    APPLY_WRAPPER,
    CHECK_LABEL,
    CYCLE_LABEL,
    CYCLE_WRAPPER,
    DEFAULT_EVERY,
    DEFAULT_HOURS,
    DOCKER_APP_BIN,
    INTERVAL_SECONDS,
    LABEL,
    REPO,
    WRAPPER,
    _label,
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


def test_the_cycle_agent_runs_the_cycle_on_the_clock_every_four_hours(tmp_path: Path) -> None:
    agent = plistlib.loads(
        render_apply_agent(
            wrapper=CYCLE_WRAPPER,
            venv=Path("/v"),
            logs=tmp_path,
            path="/x",
            hours=parse_hours(DEFAULT_HOURS, DEFAULT_EVERY),
            label=CYCLE_LABEL,
        )
    )
    assert agent["Label"] == CYCLE_LABEL and CYCLE_LABEL not in (LABEL, APPLY_LABEL)
    assert agent["ProgramArguments"] == ["/bin/bash", str(CYCLE_WRAPPER)]
    assert [slot["Hour"] for slot in agent["StartCalendarInterval"]] == [0, 4, 8, 12, 16, 20]
    assert all(slot["Minute"] == 0 for slot in agent["StartCalendarInterval"])
    assert "StartInterval" not in agent and "RunAtLoad" not in agent  # the clock, not a timer
    assert _label("cycle") == CYCLE_LABEL and _label("apply") == APPLY_LABEL
    assert _label("ingest") == LABEL


def _fake_repo(tmp_path: Path, ingest_exit: int, apply_exit: int) -> tuple[Path, Path]:
    """The cycle wrapper beside stand-ins for the two halves, each just noting that it ran."""
    scripts = tmp_path / "repo" / "scripts"
    scripts.mkdir(parents=True)
    for name in ("scheduled_cycle.sh", "schedule_common.sh"):
        shutil.copy(REPO / "scripts" / name, scripts / name)
    order = tmp_path / "order.txt"
    for name, code in (("scheduled_ingest.sh", ingest_exit), ("scheduled_apply.sh", apply_exit)):
        (scripts / name).write_text(
            f'#!/bin/bash\necho "{name} $*" >> "{order}"\nexit {code}\n', encoding="utf-8"
        )
    return scripts / "scheduled_cycle.sh", order


def _run_cycle(wrapper: Path, tmp_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "TORTOISEANDHIRE_CYCLE_AWAKE": "1",  # (no caffeinate in a test)
        "TORTOISEANDHIRE_LOG_DIR": str(tmp_path / "logs"),
    }
    return subprocess.run(
        ["/bin/bash", str(wrapper), *args], env=env, capture_output=True, text=True, timeout=30
    )


def test_the_cycle_runs_discovery_first_and_apply_only_after_it(tmp_path: Path) -> None:
    wrapper, order = _fake_repo(tmp_path, ingest_exit=0, apply_exit=0)
    done = _run_cycle(wrapper, tmp_path, "--check")
    assert done.returncode == 0
    assert order.read_text().splitlines() == ["scheduled_ingest.sh ", "scheduled_apply.sh --check"]
    [log] = (tmp_path / "logs").glob("cycle-*.log")  # its own log says what happened
    text = log.read_text()
    assert "discovery first" in text and "apply next" in text and "cycle finished" in text


def test_apply_still_runs_when_discovery_fails_and_the_cycle_says_it_failed(tmp_path: Path) -> None:
    wrapper, order = _fake_repo(tmp_path, ingest_exit=1, apply_exit=0)
    done = _run_cycle(wrapper, tmp_path)
    assert done.returncode != 0  # launchd sees that something went wrong
    assert order.read_text().splitlines() == ["scheduled_ingest.sh ", "scheduled_apply.sh "]
    [log] = (tmp_path / "logs").glob("cycle-*.log")
    assert "discovery exited with status 1" in log.read_text()

from __future__ import annotations

import plistlib
from pathlib import Path

from scripts.schedule import (
    DOCKER_APP_BIN,
    INTERVAL_SECONDS,
    LABEL,
    WRAPPER,
    agent_path,
    log_dir,
    render_agent,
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

"""Install / remove the scheduled discovery run - a macOS launchd agent (roadmap 1.6).

    python -m scripts.schedule install   # make schedule-install
    python -m scripts.schedule remove    # make schedule-remove
    python -m scripts.schedule status    # make schedule-status
    python -m scripts.schedule run-now   # make schedule-run-now

The agent runs `scripts/scheduled_ingest.sh` every 4 hours and once at login.
launchd catches up after sleep: an interval missed while the lid was closed
fires on wake (once, not once per missed interval), and it never starts a
second copy while one is still running. Logs: ~/Library/Logs/TortoiseAndHire/.

Install from the venv the runs should use - its path is written into the agent.
"""

from __future__ import annotations

import argparse
import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

LABEL = "com.tortoiseandhire.ingest"
INTERVAL_SECONDS = 4 * 60 * 60
REPO = Path(__file__).resolve().parent.parent
WRAPPER = REPO / "scripts" / "scheduled_ingest.sh"
DOCKER_APP_BIN = "/Applications/Docker.app/Contents/Resources/bin"
_BASE_PATH = ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]


def agent_path(home: Path | None = None) -> Path:
    return (home or Path.home()) / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def log_dir(home: Path | None = None) -> Path:
    return (home or Path.home()) / "Library" / "Logs" / "TortoiseAndHire"


def search_path(docker: str | None) -> str:
    """launchd's PATH is bare; give the wrapper Docker's CLI plus the usual dirs."""
    dirs = [str(Path(docker).resolve().parent)] if docker else []
    dirs += [DOCKER_APP_BIN, *_BASE_PATH]
    return ":".join(dict.fromkeys(dirs))


def render_agent(*, wrapper: Path, venv: Path, logs: Path, path: str) -> bytes:
    return plistlib.dumps(
        {
            "Label": LABEL,
            "ProgramArguments": ["/bin/bash", str(wrapper)],
            "StartInterval": INTERVAL_SECONDS,
            "RunAtLoad": True,
            "EnvironmentVariables": {
                "PATH": path,
                "TORTOISEANDHIRE_VENV": str(venv),
                "TORTOISEANDHIRE_LOG_DIR": str(logs),
            },
            # Only the wrapper's own failures land here; each run logs to its own file.
            "StandardOutPath": str(logs / "launchd.log"),
            "StandardErrorPath": str(logs / "launchd.log"),
        }
    )


def _domain() -> str:
    return f"gui/{os.getuid()}"


def _launchctl(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["launchctl", *args], check=check, capture_output=True, text=True)


def install() -> int:
    if not (Path(sys.prefix) / "bin" / "python").exists() or sys.prefix == sys.base_prefix:
        print("Run this from the project's venv (it is written into the agent).", file=sys.stderr)
        return 1
    logs = log_dir()
    logs.mkdir(parents=True, exist_ok=True)
    plist = agent_path()
    plist.parent.mkdir(parents=True, exist_ok=True)
    plist.write_bytes(
        render_agent(
            wrapper=WRAPPER,
            venv=Path(sys.prefix),
            logs=logs,
            path=search_path(shutil.which("docker")),
        )
    )
    _launchctl("bootout", f"{_domain()}/{LABEL}", check=False)  # replace an older install
    _launchctl("bootstrap", _domain(), str(plist))
    print(f"Installed {plist}\nRuns every 4 h and at login; the first run starts now.")
    print(f"Logs: {logs}")
    return 0


def remove() -> int:
    _launchctl("bootout", f"{_domain()}/{LABEL}", check=False)
    plist = agent_path()
    if plist.exists():
        plist.unlink()
        print(f"Removed {plist}")
    else:
        print("Not installed.")
    return 0


def status() -> int:
    loaded = _launchctl("print", f"{_domain()}/{LABEL}", check=False)
    if loaded.returncode != 0:
        print("Not installed.")
        return 0
    for line in loaded.stdout.splitlines():
        if any(k in line for k in ("state =", "last exit code", "run interval", "runs =")):
            print(line.strip())
    runs = sorted(log_dir().glob("ingest-*.log"))
    if runs:
        print(f"latest log: {runs[-1]}")
        print(runs[-1].read_text(encoding="utf-8")[-1500:])
    return 0


def run_now() -> int:
    _launchctl("kickstart", f"{_domain()}/{LABEL}")
    print(f"Started. Follow it in {log_dir()}")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage the scheduled discovery run.")
    parser.add_argument("action", choices=["install", "remove", "status", "run-now"])
    action = parser.parse_args().action
    handlers = {"install": install, "remove": remove, "status": status, "run-now": run_now}
    raise SystemExit(handlers[action]())


if __name__ == "__main__":
    main()

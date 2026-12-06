"""Install / remove the scheduled runs - macOS launchd agents (roadmap 1.6, 3.7).

    python -m scripts.schedule install   # make schedule-install        (discovery)
    python -m scripts.schedule remove    # make schedule-remove
    python -m scripts.schedule status    # make schedule-status
    python -m scripts.schedule run-now   # make schedule-run-now

    python -m scripts.schedule install --agent cycle [--hours 0-23] [--every 4]
                                         # make cycle-install: discovery, then apply, on the clock
    python -m scripts.schedule remove|status|run-now --agent cycle
    python -m scripts.schedule install --agent apply [--hours 0-23] [--every 4]
                                         # make apply-schedule-install (the apply worker alone)
    python -m scripts.schedule remove|status|run-now --agent apply
    python -m scripts.schedule check --agent apply      # make apply-schedule-check

**The one to use is the cycle agent**: `scripts/scheduled_cycle.sh` at 0, 4, 8, 12, 16 and 20 by the
clock, which runs discovery and, when it is done, the apply run - so apply always has everything
discovery found. Installing it removes the two agents below (they would run the same work twice).
The discovery agent alone runs `scripts/scheduled_ingest.sh` every 4 hours and once at login - an
"every 4 hours" timer that does not count the time the Mac sleeps, so it can go most of a day
without firing; the cycle's clock times do not have that problem.
The apply agent runs `scripts/scheduled_apply.sh` at the top of the chosen hours (default: every
4 hours all day, six runs: 0, 4, 8, 12, 16, 20), not at login; `check` proves launchd can run it
and read everything it needs by running one `--check` pass (nothing is filled) in a temporary agent.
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
import time
from pathlib import Path

LABEL = "com.tortoiseandhire.ingest"
APPLY_LABEL = "com.tortoiseandhire.apply"
CYCLE_LABEL = "com.tortoiseandhire.cycle"
CHECK_LABEL = "com.tortoiseandhire.apply-check"  # the temporary agent `check` runs
INTERVAL_SECONDS = 4 * 60 * 60
DEFAULT_HOURS = "0-23"
DEFAULT_EVERY = 4
REPO = Path(__file__).resolve().parent.parent
WRAPPER = REPO / "scripts" / "scheduled_ingest.sh"
APPLY_WRAPPER = REPO / "scripts" / "scheduled_apply.sh"
CYCLE_WRAPPER = REPO / "scripts" / "scheduled_cycle.sh"
DOCKER_APP_BIN = "/Applications/Docker.app/Contents/Resources/bin"
_BASE_PATH = ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]


def agent_path(home: Path | None = None, label: str = LABEL) -> Path:
    return (home or Path.home()) / "Library" / "LaunchAgents" / f"{label}.plist"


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


def parse_hours(hours: str, every: int) -> list[int]:
    """ "9-21" every 3 -> [9, 12, 15, 18, 21]: the hours the apply worker starts."""
    try:
        first, _, last = hours.partition("-")
        start, end = int(first), int(last or first)
    except ValueError as exc:
        raise ValueError(f"hours must look like 9-21, not {hours!r}") from exc
    if not (0 <= start <= end <= 23) or every < 1:
        raise ValueError("hours must be within 0-23 (first <= last) and every >= 1")
    return list(range(start, end + 1, every))


def render_apply_agent(
    *,
    wrapper: Path,
    venv: Path,
    logs: Path,
    path: str,
    hours: list[int] | None = None,
    label: str = APPLY_LABEL,
    arguments: tuple[str, ...] = (),
) -> bytes:
    """The apply agent: the wrapper at the top of each chosen hour (launchd runs a slot missed
    while the Mac slept once, on wake) and never at login. With no hours it runs once when
    loaded - that is the temporary `check` agent."""
    agent: dict[str, object] = {
        "Label": label,
        "ProgramArguments": ["/bin/bash", str(wrapper), *arguments],
        "EnvironmentVariables": {
            "PATH": path,
            "TORTOISEANDHIRE_VENV": str(venv),
            "TORTOISEANDHIRE_LOG_DIR": str(logs),
        },
        "StandardOutPath": str(logs / "launchd-apply.log"),
        "StandardErrorPath": str(logs / "launchd-apply.log"),
    }
    if hours:
        agent["StartCalendarInterval"] = [{"Hour": h, "Minute": 0} for h in hours]
    else:
        agent["RunAtLoad"] = True
    return plistlib.dumps(agent)


def _label(agent: str) -> str:
    return {"apply": APPLY_LABEL, "cycle": CYCLE_LABEL}.get(agent, LABEL)


def _log_prefix(agent: str) -> str:
    return {"apply": "apply", "cycle": "cycle"}.get(agent, "ingest")


def _domain() -> str:
    return f"gui/{os.getuid()}"


def _launchctl(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["launchctl", *args], check=check, capture_output=True, text=True)


def install(agent: str = "ingest", hours: str = DEFAULT_HOURS, every: int = DEFAULT_EVERY) -> int:
    if not (Path(sys.prefix) / "bin" / "python").exists() or sys.prefix == sys.base_prefix:
        print("Run this from the project's venv (it is written into the agent).", file=sys.stderr)
        return 1
    logs = log_dir()
    logs.mkdir(parents=True, exist_ok=True)
    label = _label(agent)
    plist = agent_path(label=label)
    plist.parent.mkdir(parents=True, exist_ok=True)
    path = search_path(shutil.which("docker"))
    if agent in ("apply", "cycle"):
        try:
            slots = parse_hours(hours, every)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 1
        plist.write_bytes(
            render_apply_agent(
                wrapper=CYCLE_WRAPPER if agent == "cycle" else APPLY_WRAPPER,
                venv=Path(sys.prefix),
                logs=logs,
                path=path,
                hours=slots,
                label=label,
            )
        )
        if agent == "cycle":  # the cycle replaces the two: left in, each would run its half twice
            for old in ("ingest", "apply"):
                _launchctl("bootout", f"{_domain()}/{_label(old)}", check=False)
                old_plist = agent_path(label=_label(old))
                if old_plist.exists():
                    old_plist.unlink()
                    print(f"Removed the separate {old} agent ({old_plist.name}).")
    else:
        plist.write_bytes(
            render_agent(wrapper=WRAPPER, venv=Path(sys.prefix), logs=logs, path=path)
        )
    _launchctl("bootout", f"{_domain()}/{label}", check=False)  # replace an older install
    _launchctl("bootstrap", _domain(), str(plist))
    if agent in ("apply", "cycle"):
        times = ", ".join(f"{h}:00" for h in slots)
        print(f"Installed {plist}\nRuns at {times} (your Mac's time), not at login.")
        if agent == "cycle":
            print("Each run: discovery first, then - when it is done - the apply run.")
        else:
            print("Fills the next forms of each ATS and ends with a notification; see the runbook.")
    else:
        print(f"Installed {plist}\nRuns every 4 h and at login; the first run starts now.")
    print(f"Logs: {logs}")
    return 0


def remove(agent: str = "ingest") -> int:
    label = _label(agent)
    _launchctl("bootout", f"{_domain()}/{label}", check=False)
    plist = agent_path(label=label)
    if plist.exists():
        plist.unlink()
        print(f"Removed {plist}")
    else:
        print("Not installed.")
    return 0


def status(agent: str = "ingest") -> int:
    label = _label(agent)
    loaded = _launchctl("print", f"{_domain()}/{label}", check=False)
    if loaded.returncode != 0:
        print("Not installed.")
        return 0
    for line in loaded.stdout.splitlines():
        if any(k in line for k in ("state =", "last exit code", "run interval", "runs =", "Hour")):
            print(line.strip())
    runs = sorted(log_dir().glob(f"{_log_prefix(agent)}-*.log"))
    if runs:
        print(f"latest log: {runs[-1]}")
        print(runs[-1].read_text(encoding="utf-8")[-1500:])
    return 0


def run_now(agent: str = "ingest") -> int:
    label = _label(agent)
    started = _launchctl("kickstart", f"{_domain()}/{label}", check=False)
    if started.returncode != 0:  # launchd's 113 is "no such service": it was never installed
        target = {"apply": "apply-schedule-install", "cycle": "cycle-install"}.get(
            agent, "schedule-install"
        )
        print(f"Not installed (launchd exit {started.returncode}): run `make {target}` first.")
        return 1
    print(f"Started. Follow it in {log_dir()}")
    return 0


def check(wait: float = 300.0) -> int:
    """Run one `--check` pass of the apply worker in a temporary launchd agent and say how it
    went: it proves launchd can start the wrapper, reach Docker and Postgres, read the private
    folder and start the browser - without filling anything. The agent is removed after."""
    if not (Path(sys.prefix) / "bin" / "python").exists() or sys.prefix == sys.base_prefix:
        print("Run this from the project's venv (it is written into the agent).", file=sys.stderr)
        return 1
    logs = log_dir()
    logs.mkdir(parents=True, exist_ok=True)
    before = set(logs.glob("apply-*.log"))
    plist = logs / f"{CHECK_LABEL}.plist"
    plist.write_bytes(
        render_apply_agent(
            wrapper=APPLY_WRAPPER,
            venv=Path(sys.prefix),
            logs=logs,
            path=search_path(shutil.which("docker")),
            label=CHECK_LABEL,
            arguments=("--check",),
        )
    )
    _launchctl("bootout", f"{_domain()}/{CHECK_LABEL}", check=False)
    _launchctl("bootstrap", _domain(), str(plist))
    code: str | None = None
    deadline = time.monotonic() + wait
    try:
        while time.monotonic() < deadline:
            time.sleep(2)
            shown = _launchctl("print", f"{_domain()}/{CHECK_LABEL}", check=False).stdout
            if "state = running" not in shown and "last exit code" in shown:
                code = next(
                    (
                        line.split("=", 1)[1].strip()
                        for line in shown.splitlines()
                        if "last exit code" in line
                    ),
                    None,
                )
                break
    finally:
        _launchctl("bootout", f"{_domain()}/{CHECK_LABEL}", check=False)
        plist.unlink(missing_ok=True)
    new = sorted(set(logs.glob("apply-*.log")) - before)
    if new:
        print(new[-1].read_text(encoding="utf-8")[-1500:])
    ok = code == "0"
    print("launchd check:", "OK" if ok else f"FAILED (exit {code})")
    return 0 if ok else 1


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage the scheduled runs.")
    parser.add_argument("action", choices=["install", "remove", "status", "run-now", "check"])
    parser.add_argument("--agent", choices=["ingest", "apply", "cycle"], default="ingest")
    parser.add_argument("--hours", default=DEFAULT_HOURS, help="apply: first-last hour, e.g. 0-23")
    parser.add_argument("--every", type=int, default=DEFAULT_EVERY, help="apply: every N hours")
    args = parser.parse_args()
    if args.action == "check":
        raise SystemExit(check())
    if args.action == "install":
        raise SystemExit(install(args.agent, args.hours, args.every))
    handlers = {"remove": remove, "status": status, "run-now": run_now}
    raise SystemExit(handlers[args.action](args.agent))


if __name__ == "__main__":
    main()

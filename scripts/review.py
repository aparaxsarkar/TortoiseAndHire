"""The review page: today's digest and the ranked queue, on this laptop only (roadmap 2.7).

    python -m scripts.review              # print the digest, serve the page, open the browser
    python -m scripts.review --port 8800
    python -m scripts.review --no-open    # don't open a browser tab
    python -m scripts.review --digest     # print the digest and stop

The page is served on 127.0.0.1 only and every change needs a token, so nothing
else - another device, another web page - can read or change it. The token is
made once and kept in the private folder (`.review-token`, readable by you
only), so restarting doesn't break a tab that is still open. If the page is
already running, this says so and starts nothing - use the tab you have. It
shows your drafted answers (from your resume and notes), the resume to use and
the apply link per job; you edit and approve answers, mark jobs applied, or
skip them. Ctrl-C stops it. Needs migration 0007 (`make migrate`).

Prints counts and posting titles only - the answers are on the page.
"""

from __future__ import annotations

import argparse
import os
import secrets
import subprocess
import threading
import webbrowser
from pathlib import Path
from typing import Literal

import httpx

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.services.judge_eval import JudgeEvalService
from app.services.review import Digest, ReviewService


def format_digest(d: Digest) -> str:
    lines = [
        f"queue: {d.queue_size:,} job(s) · new today {d.new_today:,} · "
        f"answers to approve {d.to_approve:,}",
        f"applied: {d.applied_today:,} today, {d.applied_total:,} in all",
    ]
    if d.last_discovery is not None:
        when = d.last_discovery.astimezone().strftime("%Y-%m-%d %H:%M")
        lines.append(f"last discovery run: {when} ({d.last_discovery_status})")
    else:
        lines.append("last discovery run: none yet")
    if d.new:
        lines.append("best new today:")
        lines += [f"  {c.fit_score:>3}  {c.company[:30]} - {c.title[:60]}" for c in d.new]
    return "\n".join(lines)


TOKEN_FILE = ".review-token"


def review_token(private_dir: Path) -> str:
    """The page's token: made once, then reused, so a restart keeps open tabs working."""
    path = private_dir / TOKEN_FILE
    try:
        token = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        token = ""
    if len(token) < 32:
        token = secrets.token_urlsafe(32)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(token)
    return token


def already_running(port: int) -> Literal["ours", "other"] | None:
    """Is the review page - or something else - already listening on this port?"""
    try:
        response = httpx.get(f"http://127.0.0.1:{port}/ping", timeout=1.0)
    except httpx.HTTPError:
        return None
    try:
        ours = response.json() == {"app": "tortoiseandhire-review"}
    except ValueError:
        ours = False
    return "ours" if ours else "other"


def listener(port: int) -> tuple[int, str, str] | None:
    """(pid, terminal, command) of whatever listens on this port, if macOS can say."""
    try:
        found = subprocess.run(
            ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"],
            capture_output=True, text=True, timeout=5, check=False,
        )  # fmt: skip
        pid = int(found.stdout.split()[0])
        shown = subprocess.run(
            ["ps", "-o", "tty=,command=", "-p", str(pid)],
            capture_output=True, text=True, timeout=5, check=False,
        )  # fmt: skip
        tty, _, command = shown.stdout.strip().partition(" ")
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None
    return pid, tty.strip(), command.strip()


def port_taken(port: int) -> str:
    """What to tell me when something that isn't the current page holds the port."""
    found = listener(port)
    if found and "scripts.review" in found[2]:
        pid, tty, _ = found
        where = f" in the terminal on {tty}" if tty and tty != "??" else ""
        return (
            f"An older review page is still running (pid {pid}{where}). Stop it there with "
            f"Ctrl-C - or run `kill {pid}` - then `make review` again."
        )
    what = f" ({found[2][:60]}, pid {found[0]})" if found else ""
    return f'review: port {port} is used by something else{what} - try a="--port 8800"'


def label_service() -> JudgeEvalService | None:  # pragma: no cover - reads the private folder
    """The Label tab's service (2.8), when the profile and resumes can be read."""
    from app.profile import ProfileError, load_profile
    from app.profile.resume_text import area_resumes

    try:
        return JudgeEvalService(area_resumes(load_profile(get_settings().private_dir)))
    except ProfileError:
        return None


def run(args: argparse.Namespace) -> int:  # pragma: no cover - serves until Ctrl-C
    import uvicorn

    from app.review.server import create_app

    service = ReviewService()
    print(format_digest(service.digest()))
    if args.digest:
        return 0
    url = f"http://127.0.0.1:{args.port}/"
    running = already_running(args.port)
    if running == "ours":
        print(f"The review page is already running at {url} - use the tab you have open.")
        print("(Closed it? Open that address again. Nothing new was started.)")
        return 0
    if running == "other":
        print(port_taken(args.port))
        return 1
    token = review_token(Path(get_settings().private_dir).expanduser())
    app = create_app(service, token=token, port=args.port, labels=label_service())
    print(f"review page: {url}  (Ctrl-C to stop)")
    if not args.no_open:
        threading.Timer(1.0, webbrowser.open, [url]).start()
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning", access_log=False)
    return 0


def main() -> None:  # pragma: no cover - argument plumbing
    parser = argparse.ArgumentParser(description="The review queue and daily digest.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-open", action="store_true", help="don't open a browser tab")
    parser.add_argument("--digest", action="store_true", help="print the digest and stop")
    args = parser.parse_args()
    configure_logging(get_settings())
    raise SystemExit(run(args))


if __name__ == "__main__":
    main()

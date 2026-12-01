"""The review page: today's digest and the ranked queue, on this laptop only (roadmap 2.7).

    python -m scripts.review              # print the digest, serve the page, open the browser
    python -m scripts.review --port 8800
    python -m scripts.review --no-open    # don't open a browser tab
    python -m scripts.review --digest     # print the digest and stop

The page is served on 127.0.0.1 only and needs a token made at each start, so
nothing else - another device, another web page - can read or change it. It
shows your drafted answers (from your resume and notes), the resume to use and
the apply link per job; you edit and approve answers, mark jobs applied, or
skip them. Ctrl-C stops it. Needs migration 0007 (`make migrate`).

Prints counts and posting titles only - the answers are on the page.
"""

from __future__ import annotations

import argparse
import secrets
import threading
import webbrowser

from app.core.config import get_settings
from app.core.logging import configure_logging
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


def run(args: argparse.Namespace) -> int:  # pragma: no cover - serves until Ctrl-C
    import uvicorn

    from app.review.server import create_app

    service = ReviewService()
    print(format_digest(service.digest()))
    if args.digest:
        return 0
    url = f"http://127.0.0.1:{args.port}/"
    app = create_app(service, token=secrets.token_urlsafe(32), port=args.port)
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

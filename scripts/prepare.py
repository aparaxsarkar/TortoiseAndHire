"""Prepare application packets for jobs that don't have one yet (roadmap 2.4).

    python -m scripts.prepare               # every job without a packet
    python -m scripts.prepare --refresh     # ... and rebuild packets made under older rules
    python -m scripts.prepare --limit 100   # at most 100 packets this run
    python -m scripts.prepare --json        # machine-readable report

Reads the private profile (`TORTOISEANDHIRE_PRIVATE_DIR`) and the local
database; writes `application_packets` only. Idempotent: run it as often as
you like - a job is prepared once. Prints counts only, never a value from the
profile. Exits 1 if the profile can't be loaded.
"""

from __future__ import annotations

import argparse
import json
import sys

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.packets import CURRENT, PacketProfile
from app.profile import ProfileError, load_profile
from app.services.prepare import PrepareReport, PrepareService


def format_report(report: PrepareReport, totals: dict[str, int]) -> str:
    lines = [
        f"prepared {report.prepared} new packet(s), rebuilt {report.rebuilt} "
        f"(packet rules {CURRENT.packet}, resume {CURRENT.resume}, fit {CURRENT.fit}, "
        f"eligibility {CURRENT.eligibility})"
    ]
    if report.statuses:
        lines.append(
            "this run:  " + "  ".join(f"{k} {v}" for k, v in sorted(report.statuses.items()))
        )
        lines.append(
            "resumes:   " + "  ".join(f"{k} {v}" for k, v in sorted(report.resumes.items()))
        )
    lines.append(
        f"all packets ({sum(totals.values())}): "
        + "  ".join(f"{k} {v}" for k, v in sorted(totals.items()))
    )
    return "\n".join(lines)


def run(*, refresh: bool, limit: int | None, as_json: bool) -> int:  # pragma: no cover - needs DB
    try:
        loaded = load_profile(get_settings().private_dir)
    except ProfileError as exc:
        print(f"profile: NOT OK\n{exc}", file=sys.stderr)
        return 1
    service = PrepareService(PacketProfile.from_profile(loaded.profile))
    report = service.prepare(refresh=refresh, limit=limit)
    totals = service.counts()
    if as_json:
        print(json.dumps({**report.as_dict(), "totals": totals}))
    else:
        print(format_report(report, totals))
    return 0


def main() -> None:  # pragma: no cover - argument plumbing
    parser = argparse.ArgumentParser(description="Prepare application packets for new jobs.")
    parser.add_argument(
        "--refresh", action="store_true", help="rebuild packets made under older rules"
    )
    parser.add_argument("--limit", type=int, default=None, help="at most this many packets")
    parser.add_argument("--json", action="store_true", dest="as_json", help="print a JSON report")
    args = parser.parse_args()
    configure_logging(get_settings())
    raise SystemExit(run(refresh=args.refresh, limit=args.limit, as_json=args.as_json))


if __name__ == "__main__":
    main()

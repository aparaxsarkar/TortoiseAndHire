"""Hold a company: no judging, drafting or applying for its jobs until a date.

python -m scripts.hold OpenAI --until 2027-02-01 --reason "5 applications per 180 days"
python -m scripts.hold --list
python -m scripts.hold OpenAI --release
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys

from app.db.repositories.company_holds import CompanyHoldRepository
from app.db.session import session_scope


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument(
        "company", nargs="?", help="the company's name (case and punctuation don't matter)"
    )
    parser.add_argument(
        "--until", type=dt.date.fromisoformat, help="YYYY-MM-DD: hold until this day"
    )
    parser.add_argument("--reason", help="why (kept for me)")
    parser.add_argument("--release", action="store_true", help="lift the hold")
    parser.add_argument("--list", action="store_true", help="the holds in force")
    args = parser.parse_args(argv)
    with session_scope() as session:
        repo = CompanyHoldRepository(session)
        if args.list or not args.company:
            for name, until, reason in repo.active(dt.date.today()):
                print(f"{name}: until {until}" + (f" ({reason})" if reason else ""))
            return 0
        if args.release:
            ok = repo.release(args.company)
            print("released" if ok else f"no company called {args.company!r}")
            return 0 if ok else 1
        if args.until is None:
            print("hold: --until DATE is needed", file=sys.stderr)
            return 2
        ok = repo.hold(args.company, args.until, args.reason)
        print(
            f"{args.company}: held until {args.until}"
            if ok
            else f"no company called {args.company!r}"
        )
        return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

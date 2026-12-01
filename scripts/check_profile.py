"""Validate the private profile.yml + resumes and report what's still unknown.

    python -m scripts.check_profile                       # TORTOISEANDHIRE_PRIVATE_DIR
    python -m scripts.check_profile --private-dir PATH

Also reads each area resume the way the resume judge will (roadmap 2.5b):
its text, the contact header taken off, and a check that none of the
profile's contact details are left - "NOT SENT" means that resume would never
go to the AI. The same for the notes (`about-me.md`), which go with drafting
calls only.

Prints field names and resume keys only - never a value from the profile - so
the output is safe to paste anywhere. Exits 1 if the profile can't be loaded.
Unknown (`___`) fields are fine: each just sends the applications that need it
to the review queue.
"""

from __future__ import annotations

import argparse
import sys

from app.core.config import get_settings
from app.profile import ProfileError, load_profile
from app.profile.resume_text import NOTES_FILENAME, area_resumes, load_notes


def run(private_dir: str) -> int:
    try:
        loaded = load_profile(private_dir)
    except ProfileError as exc:
        print(f"profile: NOT OK\n{exc}", file=sys.stderr)
        return 1

    resumes = ", ".join(loaded.profile.resumes.by_key())
    print(f"profile: OK (version {loaded.profile.version}) in {loaded.base_dir}")
    print(f"resumes found: {resumes}")
    for warning in loaded.warnings:
        print(f"warning: {warning}")
    for key, resume in area_resumes(loaded).items():
        if resume.safe:
            print(
                f"resume {key}: ~{resume.approx_tokens} tokens for the AI, "
                f"contact header removed ({resume.header_lines} line(s))"
            )
        else:
            print(f"resume {key}: NOT SENT to the AI - {'; '.join(resume.problems)}")
    notes = load_notes(loaded)
    if notes is None:
        print(f"notes: no {NOTES_FILENAME} - drafted answers give no reasons of your own")
    elif notes.safe:
        print(f"notes: ~{notes.approx_tokens} tokens for the drafting AI, no contact details")
    else:
        print(f"notes: NOT SENT - drafting stops until fixed: {'; '.join(notes.problems)}")
    if loaded.unknown_fields:
        print(f"unknown fields ({len(loaded.unknown_fields)}) - these go to review when asked:")
        for path in loaded.unknown_fields:
            print(f"  - {path}")
    else:
        print("unknown fields: none")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate the private applicant profile.")
    parser.add_argument(
        "--private-dir", default=None, help="defaults to TORTOISEANDHIRE_PRIVATE_DIR"
    )
    args = parser.parse_args()
    raise SystemExit(run(args.private_dir or get_settings().private_dir))


if __name__ == "__main__":
    main()

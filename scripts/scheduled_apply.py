"""One unattended run of the apply worker (roadmap 3.7) - what the launchd agent starts.

    python -m scripts.scheduled_apply            # make apply-schedule-run-now runs it via launchd
    python -m scripts.scheduled_apply --check    # everything except filling: profile, database,
                                                 # browser, confirmations - for testing the setup

Starts the dedicated browser in the background if it isn't up (no focus stolen), captures the
confirmation pages of forms I submitted, fills the next few forms of each ATS (fill-and-stop;
Submit is pressed only for an ATS that earned it, 3.6) and ends with one notification. A
human check waits 10 minutes (not 20: I'm not at the screen), then the job goes to review with
its tab left open. The wrapper `scripts/scheduled_apply.sh` adds Docker / Postgres and
`caffeinate`. Output is counts and job labels - never a personal value.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.applying import HumanCheckPolicy
from app.applying.submission import SubmitPolicy
from app.browser import ChromeError, ChromeLauncher, MacNotifier, PlaywrightBrowser
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.profile import ProfileError, load_profile
from app.services.apply import ApplyService
from app.services.autoapply import AutoApplyService
from app.services.filling import FillService
from app.services.scheduled_apply import ScheduledApplyService, SchedulePolicy
from scripts.apply import PROFILE_DIR

WAIT_MINUTES = 10.0


def run(args: argparse.Namespace) -> int:  # pragma: no cover - the browser, the profile, the DB
    settings = get_settings()
    notifier = MacNotifier()
    try:
        loaded = load_profile(settings.private_dir)
    except ProfileError as exc:
        print(f"profile: NOT OK\n{exc}", file=sys.stderr)
        notifier.notify("TortoiseAndHire: apply run failed", "The profile couldn't be read.")
        return 1
    launcher = ChromeLauncher(PROFILE_DIR)
    try:
        started = launcher.start_background()
    except ChromeError as exc:
        print(f"apply: {exc}", file=sys.stderr)
        notifier.notify("TortoiseAndHire: apply run failed", "The browser didn't start.")
        return 1
    print(f"browser: {'started' if started else 'already running'}")
    policy = SchedulePolicy(per_ats=0 if args.check else args.per_ats, max_open=args.max_open)
    with PlaywrightBrowser.connect(launcher.endpoint) as browser:
        apply = ApplyService(
            lambda: browser,
            private_dir=Path(settings.private_dir).expanduser(),
            notifier=notifier,
            human_check=HumanCheckPolicy(wait=WAIT_MINUTES * 60.0),
            leave_open=True,
            submit_policy=SubmitPolicy(daily_cap=settings.autosubmit_daily_cap),
            timezone=settings.timezone,
            mailbox=browser.mailbox(),
        )
        auto = AutoApplyService(FillService(loaded), apply)
        outcome = ScheduledApplyService(auto, apply, policy, notifier).run(notify=not args.check)
    print(f"profile: ok; summary: {outcome.summary()}")
    print(f"open forms waiting for you: {outcome.open_forms}")
    return 1 if outcome.problems else 0


def main() -> None:  # pragma: no cover - argument plumbing
    parser = argparse.ArgumentParser(description="One unattended run of the apply worker.")
    parser.add_argument("--check", action="store_true", help="fill nothing: test the setup")
    parser.add_argument("--per-ats", type=int, default=SchedulePolicy().per_ats)
    parser.add_argument("--max-open", type=int, default=SchedulePolicy().max_open)
    args = parser.parse_args()
    configure_logging(get_settings())
    raise SystemExit(run(args))


if __name__ == "__main__":
    main()

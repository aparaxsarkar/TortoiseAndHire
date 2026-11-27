"""How the fit score spreads over the stored jobs, and whether its ranking is stable (roadmap 2.3).

    python -m scripts.fit_report                 # bands, per-dimension spread, top / bottom titles
    python -m scripts.fit_report --top 30        # more titles at each end

Reads the private profile and the `jobs` table; writes nothing (packets are
roadmap 2.4). It prints job titles, points and counts only - never a skill
name, since the skills that matched say what the profile lists. A job's full
reasons belong in the local review queue (roadmap 2.7), not in terminal output.

Stability: the whole table is ranked twice, the second time from shuffled
input, and the two orders must be identical.
"""

from __future__ import annotations

import argparse
import random
import statistics
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from app.fit import Band, Fit, FitProfile, rank, score
from app.fit.score import RULES_VERSION as FIT_RULES
from app.resume_choice import RULES_VERSION as CHOICE_RULES
from app.resume_choice import choose


@dataclass(frozen=True)
class Job:
    id: str
    company: str
    title: str
    description: str | None


def score_all(jobs: Sequence[Job], profile: FitProfile) -> dict[str, tuple[Job, str, Fit]]:
    out: dict[str, tuple[Job, str, Fit]] = {}
    for job in jobs:
        choice = choose(job.title, job.description)
        out[job.id] = (job, choice.resume, score(job.title, job.description, profile, choice))
    return out


def is_stable(scored: dict[str, tuple[Job, str, Fit]], seed: int = 0) -> bool:
    items = [(key, fit) for key, (_, _, fit) in scored.items()]
    first = [key for key, _ in rank(items)]
    random.Random(seed).shuffle(items)
    return first == [key for key, _ in rank(items)]


def _quantiles(values: list[int]) -> str:
    median = f"median {statistics.median(values):.0f}"
    if len(values) < 2:
        return f"min {min(values)}  {median}  max {max(values)}"
    q = statistics.quantiles(values, n=10)
    return f"min {min(values)}  p10 {q[0]:.0f}  {median}  p90 {q[-1]:.0f}  max {max(values)}"


def summary(scored: dict[str, tuple[Job, str, Fit]], top: int) -> str:
    fits = [fit for _, _, fit in scored.values()]
    out = [f"fit rules {FIT_RULES}, resume rules {CHOICE_RULES}: {len(fits)} jobs"]
    bands = Counter(fit.band for fit in fits)
    out.append("bands: " + "  ".join(f"{b} {bands[b]} ({bands[b] / len(fits):.0%})" for b in Band))
    out.append(f"total     {_quantiles([f.total for f in fits])}")
    for name in ("skills", "level", "function"):
        out.append(f"{name:9} {_quantiles([f.dimension(name).points for f in fits])}")
    no_description = [f.total for j, _, f in scored.values() if not j.description]
    if no_description:
        out.append(f"no description ({len(no_description)} jobs): {_quantiles(no_description)}")
    by_resume: dict[str, list[int]] = {}
    for _, resume, fit in scored.values():
        by_resume.setdefault(resume, []).append(fit.total)
    out.append(
        "median by resume: "
        + "  ".join(
            f"{k} {statistics.median(v):.0f} (n={len(v)})" for k, v in sorted(by_resume.items())
        )
    )
    ranked = rank([(key, fit) for key, (_, _, fit) in scored.items()])

    def line(key: str) -> str:
        job, resume, fit = scored[key]
        points = " ".join(f"{d.name[0]}{d.points}" for d in fit.dimensions)
        return f"  {fit.total:3} [{points}] {resume:8} {job.company[:22]:22} | {job.title[:70]}"

    out.append(f"top {top}:")
    out.extend(line(key) for key, _ in ranked[:top])
    out.append(f"bottom {top}:")
    out.extend(line(key) for key, _ in ranked[-top:])
    out.append(f"ranking stable under shuffled input: {'yes' if is_stable(scored) else 'NO'}")
    return "\n".join(out)


def _load() -> tuple[list[Job], FitProfile]:  # pragma: no cover - needs the personal DB + profile
    from sqlalchemy import select

    from app.core.config import get_settings
    from app.db.session import session_scope
    from app.models.company import Company
    from app.models.job import Job as JobRow
    from app.profile import load_profile

    profile = FitProfile.from_profile(load_profile(get_settings().private_dir).profile)
    query = select(JobRow.id, Company.name, JobRow.title, JobRow.description_text).join(
        Company, Company.id == JobRow.company_id
    )
    with session_scope() as session:
        jobs = [Job(str(i), c, t, d) for i, c, t, d in session.execute(query)]
    return jobs, profile


def main() -> None:  # pragma: no cover - argument plumbing
    parser = argparse.ArgumentParser(description="Fit-score spread and ranking stability.")
    parser.add_argument("--top", type=int, default=15)
    args = parser.parse_args()
    jobs, profile = _load()
    started = time.monotonic()
    scored = score_all(jobs, profile)
    print(summary(scored, args.top))
    print(f"scored in {time.monotonic() - started:.0f} s")


if __name__ == "__main__":
    main()

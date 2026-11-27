"""scripts/fit_report: the summary prints points and counts, never a skill name."""

from __future__ import annotations

from app.fit import FitProfile
from scripts.fit_report import Job, is_stable, score_all, summary

PROFILE = FitProfile.of(["Python", "PyTorch", "Kubernetes"], ["B.S."])
JOBS = [
    Job("1", "Acme", "Software Engineer Intern", "Requirements:\n- Python\n- Kubernetes"),
    Job("2", "Acme", "Machine Learning Engineer", "Requirements:\n- PyTorch"),
    Job("3", "Beta", "Software Engineer III", "Requirements:\n- Java\n- Scala"),
    Job("4", "Beta", "Research Scientist", None),
    Job("5", "Gamma", "Hardware Reliability Engineer", "Requirements:\n- Python"),
]


def test_summary_ranks_and_reports_without_skill_names() -> None:
    scored = score_all(JOBS, PROFILE)
    assert {key: resume for key, (_, resume, _) in scored.items()} == {
        "1": "sde", "2": "ml", "3": "sde", "4": "research", "5": "sde",
    }  # fmt: skip
    text = summary(scored, top=2)
    lines = text.splitlines()
    assert lines[0].endswith(": 5 jobs")
    assert "no description (1 jobs)" in text
    assert "Software Engineer Intern" in lines[lines.index("top 2:") + 1]
    assert "Software Engineer III" in text.split("bottom 2:")[1]
    assert lines[-1] == "ranking stable under shuffled input: yes"
    for skill in ("python", "pytorch", "kubernetes", "java", "scala"):
        assert skill not in text.lower()


def test_is_stable() -> None:
    assert is_stable(score_all(JOBS, PROFILE), seed=3)

from __future__ import annotations

from pathlib import Path

import pytest

from app.sources.registry import available
from scripts.run_ingestion import load_plan

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_load_plan_reads_the_checked_in_config() -> None:
    plan = load_plan(REPO_ROOT / "config" / "sources.yml")
    assert set(plan) <= set(available())
    assert plan  # not empty
    assert all(isinstance(targets, list) and targets for targets in plan.values())


def test_load_plan_rejects_an_unknown_source(tmp_path: Path) -> None:
    path = tmp_path / "sources.yml"
    path.write_text("sources:\n  monster:\n    - some-token\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="monster"):
        load_plan(path)


def test_load_plan_skips_sources_with_no_targets(tmp_path: Path) -> None:
    path = tmp_path / "sources.yml"
    path.write_text("sources:\n  greenhouse: []\n  lever:\n    - acme\n", encoding="utf-8")
    assert load_plan(path) == {"lever": ["acme"]}


def test_load_plan_handles_an_empty_file(tmp_path: Path) -> None:
    path = tmp_path / "sources.yml"
    path.write_text("", encoding="utf-8")
    assert load_plan(path) == {}


def test_check_profile_reports_field_names_never_values(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.check_profile import run

    (tmp_path / "resumes").mkdir()
    for key in ("sde", "ml", "cv", "research", "master"):
        (tmp_path / "resumes" / f"{key}.pdf").write_bytes(key.encode())
    (tmp_path / "profile.yml").write_text(
        "version: 1\n"
        "personal: {first_name: Zed, last_name: Example, email: z@example.com, phone: '555'}\n"
        "links: {github: ___}\n"
        "resumes: {sde: resumes/sde.pdf, ml: resumes/ml.pdf, cv: resumes/cv.pdf,"
        " research: resumes/research.pdf, master: resumes/master.pdf}\n",
        encoding="utf-8",
    )
    assert run(str(tmp_path)) == 0
    out = capsys.readouterr().out
    assert "profile: OK" in out
    assert "links.github" in out
    for value in ("Zed", "Example", "z@example.com", "555"):
        assert value not in out
    assert "notes: no about-me.md" in out

    (tmp_path / "about-me.md").write_text("## Why\nI like robots.\n", encoding="utf-8")
    run(str(tmp_path))
    assert "notes: ~" in capsys.readouterr().out
    (tmp_path / "about-me.md").write_text("Write to z@exam ple.com\n", encoding="utf-8")
    run(str(tmp_path))
    out = capsys.readouterr().out
    assert "notes: NOT SENT - drafting stops until fixed: still contains personal.email" in out
    assert "exam ple" not in out


def test_check_profile_fails_cleanly_without_a_profile(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from scripts.check_profile import run

    assert run(str(tmp_path)) == 1
    assert "NOT OK" in capsys.readouterr().err


def test_a_country_is_spelled_as_a_country_list_spells_it() -> None:
    from app.services.filling import _country_option

    assert _country_option("USA") == "United States"
    assert _country_option("United States of America") == "United States"
    assert _country_option("India") == "India" and _country_option(None) is None

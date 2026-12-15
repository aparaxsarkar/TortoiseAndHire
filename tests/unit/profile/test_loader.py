"""The profile loader (ADR-0014). Every value here is made up - never real data."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.profile import RESUME_KEYS, ProfileError, load_profile

SECRET = "sentinel-value-that-must-never-be-echoed"

VALID = """
version: 1
personal:
  first_name: Ada
  last_name: Lovelace
  preferred_name: ___
  email: ada@example.com
  phone: "+1 (555) 010-0000"
  address:
    city: Springfield
    state: NJ
    postal_code: "07000"
links:
  github: https://github.com/example
  google_scholar: ___
work_authorization:
  authorized_us: yes
  require_sponsorship_now_or_future: no
  require_sponsorship_now: ___
  status: Example Status
  status_dropdown_labels: [Example Status, ___]
  ead_start: 2027-05-01
  hold_clearance: no
logistics:
  willing_to_relocate: yes
  relocation_locations: [Any]
  earliest_start_date: 2027-05-15
  earliest_start_internship: 2027-01
compensation:
  salary_expectation: 100000
previous_employers:
  - names: [Initech, Initrode]
    worked_here_before: yes
education:
  - school: Example University
    degree: Master of Science
    major: Computer Science
    gpa: "4.0"
    start: 2025-08
experience:
  - company: Initech
    title: Intern
    bullets: [Did a thing.]
skills:
  languages: [Python]
eeo:
  gender: decline
  hispanic_latino: decline
  veteran_status: no
  sexual_orientation: decline
resumes:
  sde: resumes/a.pdf
  ml: "resumes/b with spaces.pdf"
  cv: resumes/c.pdf
  research: resumes/d.pdf
  master: resumes/master.pdf
long_answers:
  mode: generate_per_job
  notes: |
"""


def _make_dir(tmp_path: Path, yaml_text: str = VALID, *, identical: tuple[str, ...] = ()) -> Path:
    (tmp_path / "resumes").mkdir()
    for i, name in enumerate(["a.pdf", "b with spaces.pdf", "c.pdf", "d.pdf", "master.pdf"]):
        content = b"same" if name in identical else f"resume {i}".encode()
        (tmp_path / "resumes" / name).write_bytes(content)
    (tmp_path / "profile.yml").write_text(yaml_text, encoding="utf-8")
    return tmp_path


def test_a_valid_profile_loads_with_hand_edited_yaml_types_normalised(tmp_path: Path) -> None:
    loaded = load_profile(_make_dir(tmp_path))
    p = loaded.profile
    assert p.personal.first_name == "Ada"
    assert p.personal.address.state == ["NJ"]  # single value -> one-item fallback list
    assert p.work_authorization.authorized_us is True
    assert p.work_authorization.require_sponsorship_now_or_future is False
    assert p.work_authorization.ead_start == "2027-05-01"  # YAML date -> form text
    assert p.work_authorization.hold_clearance is False
    assert p.logistics.earliest_start_date == "2027-05-15"
    assert p.logistics.earliest_start_internship == "2027-01"
    assert p.compensation.salary_expectation == "100000"  # YAML int -> form text
    assert p.education[0].start == "2025-08"
    assert p.eeo.gender == "decline"
    assert p.eeo.hispanic_latino == "decline"
    assert p.eeo.sexual_orientation == ["decline"]
    assert p.long_answers.notes is None  # empty block -> unknown


def test_placeholders_become_unknown_and_are_reported_by_path(tmp_path: Path) -> None:
    loaded = load_profile(_make_dir(tmp_path))
    assert loaded.profile.personal.preferred_name is None
    assert loaded.profile.work_authorization.require_sponsorship_now is None
    for path in (
        "work_authorization.require_sponsorship_now",
        "work_authorization.us_citizen",  # absent key counts as unknown too
        "education[0].gpa_scale",
    ):
        assert path in loaded.unknown_fields
    assert "personal.first_name" not in loaded.unknown_fields


def test_genuinely_optional_fields_stay_none_but_are_not_reported(tmp_path: Path) -> None:
    loaded = load_profile(_make_dir(tmp_path))
    assert loaded.profile.links.google_scholar is None
    for path in (
        "personal.preferred_name",
        "links.google_scholar",
        "links.portfolio",
        "education[0].gpa_4_scale",
        "education[0].end_alt",
        "long_answers.notes",
    ):
        assert path not in loaded.unknown_fields


def test_a_placeholder_inside_a_dropdown_list_is_dropped_not_fatal(tmp_path: Path) -> None:
    loaded = load_profile(_make_dir(tmp_path))
    assert loaded.profile.work_authorization.status_dropdown_labels == ["Example Status"]


def test_resume_paths_resolve_inside_the_private_dir(tmp_path: Path) -> None:
    loaded = load_profile(_make_dir(tmp_path))
    for key in (*RESUME_KEYS, "master"):
        path = loaded.resume_path(key)
        assert path.is_file()
        assert path.is_relative_to(tmp_path.resolve())
    assert loaded.resume_path("ml").name == "b with spaces.pdf"
    assert loaded.warnings == ()


def test_identical_resume_files_are_a_warning_not_an_error(tmp_path: Path) -> None:
    loaded = load_profile(_make_dir(tmp_path, identical=("a.pdf", "b with spaces.pdf")))
    assert loaded.warnings == ("resumes sde, ml are identical files",)


def test_missing_profile_file(tmp_path: Path) -> None:
    with pytest.raises(ProfileError, match=r"no profile\.yml"):
        load_profile(tmp_path)


def test_invalid_yaml_names_the_line_not_the_content(tmp_path: Path) -> None:
    _make_dir(tmp_path, f"version: 1\npersonal: [unclosed {SECRET}\n")
    with pytest.raises(ProfileError, match="not valid YAML") as info:
        load_profile(tmp_path)
    assert SECRET not in str(info.value)


def test_a_typo_in_a_key_is_an_error_naming_the_field_but_never_the_value(tmp_path: Path) -> None:
    _make_dir(tmp_path, VALID.replace("  authorized_us: yes", f"  authorised_us: {SECRET}"))
    with pytest.raises(ProfileError, match=r"work_authorization\.authorised_us") as info:
        load_profile(tmp_path)
    assert SECRET not in str(info.value)


def test_a_bad_value_is_reported_without_echoing_it(tmp_path: Path) -> None:
    _make_dir(tmp_path, VALID.replace("ada@example.com", SECRET))
    with pytest.raises(ProfileError, match=r"personal\.email") as info:
        load_profile(tmp_path)
    assert SECRET not in str(info.value)


def test_a_required_field_left_as_placeholder_is_an_error(tmp_path: Path) -> None:
    _make_dir(tmp_path, VALID.replace("first_name: Ada", "first_name: ___"))
    with pytest.raises(ProfileError, match=r"personal\.first_name"):
        load_profile(tmp_path)


def test_list_items_are_located_by_index(tmp_path: Path) -> None:
    _make_dir(tmp_path, VALID.replace("    degree: Master of Science\n", ""))
    with pytest.raises(ProfileError, match=r"education\[0\]\.degree"):
        load_profile(tmp_path)


def test_a_missing_resume_file_names_the_key_only(tmp_path: Path) -> None:
    _make_dir(tmp_path)
    (tmp_path / "resumes" / "c.pdf").unlink()
    with pytest.raises(ProfileError, match=r"resumes\.cv: file not found") as info:
        load_profile(tmp_path)
    assert "c.pdf" not in str(info.value)


def test_a_resume_path_cannot_escape_the_private_dir(tmp_path: Path) -> None:
    private = tmp_path / "private"
    private.mkdir()
    (tmp_path / "outside.pdf").write_bytes(b"x")
    _make_dir(private, VALID.replace("resumes/c.pdf", "../outside.pdf"))
    with pytest.raises(ProfileError, match=r"resumes\.cv: path must stay inside"):
        load_profile(private)


def test_tilde_in_the_private_dir_is_expanded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    _make_dir(tmp_path)
    assert load_profile("~").base_dir == tmp_path.resolve()


def test_a_listed_document_must_exist_and_stay_inside_the_private_dir(tmp_path: Path) -> None:
    _make_dir(tmp_path, VALID + "documents:\n  transcript: papers/t.pdf\n")
    with pytest.raises(ProfileError, match=r"documents\.transcript: file not found"):
        load_profile(tmp_path)
    (tmp_path / "papers").mkdir()
    (tmp_path / "papers" / "t.pdf").write_bytes(b"%PDF")
    loaded = load_profile(tmp_path)
    assert loaded.document_path("transcript") == (tmp_path / "papers" / "t.pdf").resolve()
    (tmp_path / "profile.yml").write_text(
        VALID + "documents:\n  transcript: ../t.pdf\n", encoding="utf-8"
    )
    with pytest.raises(ProfileError, match=r"documents\.transcript: path must stay inside"):
        load_profile(tmp_path)


def test_no_document_listed_means_none(tmp_path: Path) -> None:
    _make_dir(tmp_path)
    assert load_profile(tmp_path).document_path("transcript") is None

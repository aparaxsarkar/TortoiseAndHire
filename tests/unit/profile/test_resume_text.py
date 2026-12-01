"""Resume text for the AI: the contact header goes, nothing personal is left (roadmap 2.5b).

Every name, address and number here is made up.
"""

from __future__ import annotations

from pathlib import Path

from app.profile import load_profile
from app.profile.model import Profile
from app.profile.resume_text import (
    ContactDetails,
    area_resumes,
    extract_text,
    load_notes,
    load_resume,
    redact,
)
from app.profile.resume_text import _still_present as _still_present


def make_pdf(lines: list[str]) -> bytes:
    """A one-page PDF with these lines of text (Helvetica, no compression)."""

    def esc(text: str) -> str:
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    body = " ".join(f"({esc(line)}) Tj T*" for line in lines)
    content = f"BT /F1 11 Tf 14 TL 72 760 Td {body} ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792]"
        " /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        f"<< /Length {len(content)} >>\nstream\n{content}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{obj}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    ).encode()
    return out


CONTACTS = ContactDetails(
    names=(("personal.first_name", "Ada"), ("personal.last_name", "Lovelace")),
    email="ada.lovelace@example.com",
    phone="+1 (555) 010-4477",
    address=(
        ("personal.address.street", "12 Analytical Way"),
        ("personal.address.postal_code", "07001"),
    ),
    links=(("links.github", "https://github.com/ada-example"),),
)

RESUME = [
    "Ada Lovelace",
    "ada.lovelace@example.com | 555.010.4477 | github.com/ada-example | Springfield, NJ",
    "EDUCATION",
    "Example University, Springfield, NJ   M.S. Computer Science   2027",
    "EXPERIENCE",
    "Initech - Software Engineer Intern, Springfield, NJ",
    "- Built data pipelines in Python and SQL.",
]

VALUES = (
    "Ada",
    "Lovelace",
    "ada.lovelace@example.com",
    "4477",
    "Analytical",
    "07001",
    "ada-example",
)


def test_a_pdfs_text_is_read_line_by_line(tmp_path: Path) -> None:
    path = tmp_path / "r.pdf"
    path.write_bytes(make_pdf(["First line", "Second (line)"]))
    assert extract_text(path).splitlines() == ["First line", "Second (line)"]


def test_the_contact_header_goes_and_locations_in_entries_stay() -> None:
    result = redact("\n".join(RESUME), CONTACTS)
    assert result.header_lines == 2
    assert result.text.splitlines()[0] == "EDUCATION"
    assert "Springfield, NJ" in result.text  # where the school and the job were
    assert "Built data pipelines in Python and SQL." in result.text
    assert result.safe and result.replaced == () and result.problems == ()
    for value in VALUES:
        assert value not in result.text


def test_details_below_the_header_are_replaced_whatever_their_formatting() -> None:
    text = "\n".join(
        [
            *RESUME,
            "References: Ada  Lovelace, (555) 010 4477, ADA.LOVELACE@EXAMPLE.COM",
            "Code: https://www.github.com/ada-example/ - 12 Analytical Way, 07001",
        ]
    )
    result = redact(text, CONTACTS)
    assert result.safe
    for value in VALUES:
        assert value.lower() not in result.text.lower()
    assert "[name]" in result.text and "[phone]" in result.text and "[email]" in result.text
    assert set(result.replaced) == {
        "personal.first_name",
        "personal.last_name",
        "personal.email",
        "personal.phone",
        "personal.address.street",
        "personal.address.postal_code",
        "links.github",
    }


def test_the_check_catches_what_the_replacement_missed() -> None:
    # Separators the phone pattern doesn't know; an email written with spaces.
    contacts = ContactDetails(email="al1815@example.com", phone="555 010 4477")
    text = "EDUCATION\nCall 555/010/4477 or write to al1815 @ example.com"
    result = redact(text, contacts)
    assert not result.safe
    assert result.problems == ("still contains personal.email", "still contains personal.phone")
    for problem in result.problems:  # field names, never values
        assert "al1815" not in problem and "4477" not in problem


def test_a_link_written_with_spaces_is_caught() -> None:
    contacts = ContactDetails(links=(("links.github", "https://github.com/qx-builds"),))
    result = redact("EDUCATION\nCode at github . com / qx-builds", contacts)
    assert result.problems == ("still contains links.github",)


def test_the_check_stands_on_its_own() -> None:
    # Called directly: whatever produced the text, a name left in it is found.
    found = _still_present("EDUCATION\nAda wrote this.", CONTACTS)
    assert found == ["personal.first_name"]


def test_without_a_section_heading_nothing_is_cut_but_details_are_still_replaced() -> None:
    result = redact("Ada Lovelace\nada.lovelace@example.com\nBuilt pipelines.", CONTACTS)
    assert result.header_lines == 0
    assert result.text == "[name] [name]\n[email]\nBuilt pipelines."
    assert result.safe


def test_a_heading_too_far_down_is_not_the_end_of_the_header() -> None:
    lines = ["Ada Lovelace", *[f"line {i}" for i in range(20)], "EDUCATION", "School"]
    assert redact("\n".join(lines), CONTACTS).header_lines == 0


def test_no_text_is_a_problem() -> None:
    result = redact("Ada Lovelace\nEDUCATION\n", CONTACTS)
    assert result.text == "EDUCATION"  # the heading itself is kept
    empty = redact("", CONTACTS)
    assert not empty.safe and empty.problems == ("no text could be read",)


def test_short_or_missing_contact_values_are_skipped() -> None:
    contacts = ContactDetails(names=(("personal.first_name", "A"),), phone="555-01")
    result = redact("EDUCATION\nA school, 555-01", contacts)
    assert result.text == "EDUCATION\nA school, 555-01" and result.safe


def test_an_unreadable_file_is_a_problem_not_an_exception(tmp_path: Path) -> None:
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"not a pdf at all")
    result = load_resume(path, CONTACTS)
    assert result.problems == ("not a readable PDF",) and result.text == ""


def test_contact_details_come_from_the_profile() -> None:
    profile = Profile.model_validate(
        {
            "version": 1,
            "personal": {
                "first_name": "Ada",
                "last_name": "Lovelace",
                "email": "ada@example.com",
                "phone": "555 010 4477",
                "address": {"street": "12 Analytical Way", "city": "Springfield"},
            },
            "links": {"linkedin": "https://linkedin.com/in/ada-example", "github": " "},
            "resumes": {
                "sde": "a.pdf",
                "ml": "b.pdf",
                "cv": "c.pdf",
                "research": "d.pdf",
                "master": "m.pdf",
            },
        }
    )
    contacts = ContactDetails.from_profile(profile)
    assert contacts.names == (
        ("personal.first_name", "Ada"),
        ("personal.last_name", "Lovelace"),
    )
    assert (contacts.email, contacts.phone) == ("ada@example.com", "555 010 4477")
    assert contacts.address == (("personal.address.street", "12 Analytical Way"),)  # city stays
    assert contacts.links == (("links.linkedin", "https://linkedin.com/in/ada-example"),)


def test_area_resumes_reads_the_four_areas_never_the_master(tmp_path: Path) -> None:
    (tmp_path / "resumes").mkdir()
    for key in ("sde", "ml", "cv", "research", "master"):
        lines = [*RESUME, f"- The {key} resume."]
        (tmp_path / "resumes" / f"{key}.pdf").write_bytes(make_pdf(lines))
    (tmp_path / "profile.yml").write_text(
        "version: 1\n"
        "personal: {first_name: Ada, last_name: Lovelace, email: ada.lovelace@example.com,"
        " phone: '+1 555 010 4477'}\n"
        "resumes: {sde: resumes/sde.pdf, ml: resumes/ml.pdf, cv: resumes/cv.pdf,"
        " research: resumes/research.pdf, master: resumes/master.pdf}\n",
        encoding="utf-8",
    )
    resumes = area_resumes(load_profile(tmp_path))
    assert list(resumes) == ["sde", "ml", "cv", "research"]
    for key, resume in resumes.items():
        assert resume.safe and f"The {key} resume." in resume.text
        assert "Ada" not in resume.text and "4477" not in resume.text
        assert resume.approx_tokens == len(resume.text) // 4


def _profile_dir(tmp_path: Path) -> Path:
    (tmp_path / "resumes").mkdir()
    paths = []
    for key in ("sde", "ml", "cv", "research", "master"):
        (tmp_path / "resumes" / f"{key}.pdf").write_bytes(make_pdf(RESUME))
        paths.append(f"{key}: resumes/{key}.pdf")
    (tmp_path / "profile.yml").write_text(
        "version: 1\n"
        "personal: {first_name: Ada, last_name: Lovelace, email: ada.lovelace@example.com,"
        " phone: '+1 555 010 4477'}\n"
        f"resumes: {{{', '.join(paths)}}}\n",
        encoding="utf-8",
    )
    return tmp_path


def test_without_notes_there_are_none(tmp_path: Path) -> None:
    assert load_notes(load_profile(_profile_dir(tmp_path))) is None


def test_notes_keep_their_top_lose_comments_and_contact_details(tmp_path: Path) -> None:
    base = _profile_dir(tmp_path)
    (base / "about-me.md").write_text(
        "<!-- a note to self:\nnever sent -->\n"
        "## Projects I enjoy\nAda Lovelace here: I like engines.\n"
        "## Why\nMail ada.lovelace@example.com any time.\n",
        encoding="utf-8",
    )
    notes = load_notes(load_profile(base))
    assert notes is not None and notes.safe
    assert notes.text.startswith("## Projects I enjoy")  # a heading on top is not a header to cut
    assert "never sent" not in notes.text and notes.header_lines == 0
    assert "[name] here: I like engines." in notes.text and "[email]" in notes.text
    assert "personal.email" in notes.replaced and "Ada" not in notes.text


def test_notes_that_still_hold_a_contact_detail_are_a_problem(tmp_path: Path) -> None:
    base = _profile_dir(tmp_path)
    (base / "about-me.md").write_text("call 555/010/4477\n", encoding="utf-8")
    notes = load_notes(load_profile(base))
    assert notes is not None and notes.problems == ("still contains personal.phone",)


def test_unreadable_notes_are_a_problem(tmp_path: Path) -> None:
    base = _profile_dir(tmp_path)
    (base / "about-me.md").write_bytes(b"\xff\xfe\xfa")
    notes = load_notes(load_profile(base))
    assert notes is not None and not notes.safe

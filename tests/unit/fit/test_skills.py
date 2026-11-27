"""The skill vocabulary, the profile's skills as terms, and how a posting names them."""

from __future__ import annotations

import pytest

from app.fit import VOCABULARY, posting_mentions, profile_terms
from app.fit.skills import vocabulary_with


def _names(text: str) -> list[str]:
    return [m.term for m in posting_mentions(text, VOCABULARY)]


def test_vocabulary_names_are_unique() -> None:
    names = [t.name for t in VOCABULARY]
    assert len(names) == len(set(names))


@pytest.mark.parametrize(
    ("entries", "terms"),
    [
        (["C/C++"], ["c", "c++"]),
        (["PostgreSQL", "postgres"], ["postgres"]),
        (["Scikit Learn"], ["scikit-learn"]),
        (["Amazon Web Services (AWS)"], ["aws"]),
        (["TensorFlow / Keras"], ["tensorflow", "keras"]),
        (["iOS", "SLAM", "R", "Go"], ["ios", "slam", "r", "go"]),
        (["Golang", "k8s", "Node"], ["go", "kubernetes", "node.js"]),
        (["Unreal Engine"], ["unreal engine"]),  # unknown: matched literally
        (["x", "  "], []),  # too short to match literally
    ],
)
def test_profile_terms(entries: list[str], terms: list[str]) -> None:
    assert [t.name for t in profile_terms(entries)] == terms


def test_an_unknown_profile_skill_is_matched_literally() -> None:
    terms = vocabulary_with(profile_terms(["Unreal Engine", "Python"]))
    assert [m.term for m in posting_mentions("We use Unreal Engine 5.", terms)] == ["unreal engine"]


@pytest.mark.parametrize(
    ("text", "present", "absent"),
    [
        ("Proficient in C/C++ and Go.", ["c++", "c", "go"], []),
        ("A Series C startup with a go-to-market team.", [], ["c", "go"]),
        ("Python or R for analysis. R&D budget.", ["python", "r"], []),
        ("Our R&D team", [], ["r"]),
        ("JavaScript and Java", ["java", "javascript"], []),
        ("Ray, Kubeflow and MLflow", ["ray", "mlops"], []),
        ("Ray Smith will be your manager", [], ["ray"]),
        ("Retrieval-augmented generation (RAG)", ["rag"], []),
        ("Spring Boot microservices", ["spring", "microservices"], []),
        ("Swift and SwiftUI on iOS", ["swift", "ios"], []),
        ("Taylor Swift tickets", [], ["swift"]),
    ],
)
def test_short_names_need_context(text: str, present: list[str], absent: list[str]) -> None:
    names = _names(text)
    assert all(n in names for n in present), names
    assert not any(n in names for n in absent), names


def test_no_text_names_nothing() -> None:
    assert posting_mentions(None, VOCABULARY) == []
    assert posting_mentions("", VOCABULARY) == []


def test_a_term_is_named_once_and_quoted_verbatim() -> None:
    [mention] = posting_mentions("PYTHON here. Python there.", VOCABULARY)
    assert (mention.term, mention.quote, mention.preferred) == ("python", "PYTHON", False)


POSTING = """\
About the role
You will build services in Python and Java.

Requirements:
- Experience with PyTorch, TensorFlow, or JAX
- SQL
- Docker and Kubernetes

Nice to have
- Rust
- Experience with Go
"""


def test_requirements_alternatives_and_nice_to_haves() -> None:
    by_term = {m.term: m for m in posting_mentions(POSTING, VOCABULARY)}
    assert set(by_term) == {
        "python", "java", "pytorch", "tensorflow", "jax", "sql", "docker", "kubernetes",
        "rust", "go",
    }  # fmt: skip
    # one line offering alternatives -> one any-of group
    assert by_term["pytorch"].group == by_term["tensorflow"].group == by_term["jax"].group
    # "and" is not an alternative
    assert by_term["docker"].group != by_term["kubernetes"].group
    assert by_term["python"].group != by_term["java"].group
    # a header ends the section before it; "Nice to have" starts a preferred one
    assert not by_term["sql"].preferred
    assert by_term["rust"].preferred and by_term["go"].preferred
    assert len({m.group for m in by_term.values()}) == 8


def test_named_as_required_anywhere_is_required() -> None:
    text = "Nice to have:\n- Python\n\nRequirements:\n- Python and SQL"
    by_term = {m.term: m for m in posting_mentions(text, VOCABULARY)}
    assert not by_term["python"].preferred


def test_a_sentence_can_say_its_own_term_is_a_plus() -> None:
    text = "Strong Java skills. Familiarity with Kubernetes is a plus."
    by_term = {m.term: m for m in posting_mentions(text, VOCABULARY)}
    assert not by_term["java"].preferred
    assert by_term["kubernetes"].preferred


@pytest.mark.parametrize(
    "line",
    ["- Preferred qualifications", "1. Nice to have", "This is a long sentence that ends."],
)
def test_bullets_and_sentences_are_not_headers(line: str) -> None:
    # A bullet that says "preferred" doesn't open a preferred section for what follows.
    text = f"{line}\nPython"
    [mention] = posting_mentions(text, VOCABULARY)
    assert not mention.preferred


@pytest.mark.parametrize(
    "header", ["PREFERRED SKILLS", "Bonus points:", "Preferred Qualifications", "Nice-to-haves"]
)
def test_preferred_headers(header: str) -> None:
    [mention] = posting_mentions(f"{header}\n- Python\n", VOCABULARY)
    assert mention.preferred

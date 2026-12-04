"""Where a job's application form is (roadmap 3.4): only on a page Greenhouse itself hosts."""

from __future__ import annotations

from app.services.autoapply import _apply_url


def test_a_greenhouse_form_is_only_filled_where_greenhouse_hosts_it() -> None:
    hosted = {"absolute_url": "https://job-boards.greenhouse.io/acme/jobs/1"}
    assert _apply_url("greenhouse", hosted) == hosted["absolute_url"]
    assert _apply_url("greenhouse", {"absolute_url": "https://boards.greenhouse.io/a/jobs/1"})
    assert _apply_url("greenhouse", {"absolute_url": "https://careers.acme.com/?gh_jid=1"}) is None
    assert _apply_url("greenhouse", {"absolute_url": "https://greenhouse.io.evil.test/x"}) is None
    assert _apply_url("greenhouse", {}) is None


def test_a_lever_form_is_the_apply_page() -> None:
    assert _apply_url("lever", {"hostedUrl": "https://jobs.lever.co/a/1"}) == (
        "https://jobs.lever.co/a/1/apply"
    )


def test_a_greenhouse_multi_select_is_found_with_or_without_the_brackets_in_its_id() -> None:
    from app.services.filling import _selector

    both = _selector("greenhouse", "question_1[]")
    assert '[id="question_1[]"]' in both and '[id="question_1"]' in both
    assert _selector("greenhouse", "question_2") == '[id="question_2"]'

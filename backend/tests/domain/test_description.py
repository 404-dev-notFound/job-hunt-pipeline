"""When a posting says enough to be judged, and finding the posting inside a whole page."""
import json

import pytest

from jhp.domain import description as d
from tests.description_texts import ML_TEXT, WHOLE_PAGE


def test_the_limit_is_300_characters():
    assert not d.has_description(None) and not d.has_description("") and not d.has_description("x" * 299)
    assert d.has_description("x" * 300)


@pytest.mark.parametrize("role", ["Machine Learning Engineer - Payments", "machine learning engineer", "Machine Learning Engineer \u2013 Payments"])
def test_a_whole_page_is_cut_to_start_at_the_role(role):
    text = d.text_from_whole_page(WHOLE_PAGE, role)
    assert text and text.startswith("Machine Learning Engineer") and "Home Jobs" not in text and "ranking models" in text


@pytest.mark.parametrize("page", [
    "Careers at Acme Example. " + "We use cookies to improve your experience. " * 20,  # does not name the role
    "Machine Learning Engineer. Sign in to continue. " + "Forgot your password? " * 30,  # names it, says nothing about it
    "Machine Learning Engineer. Requirements: experience.",  # too short
    "",
])
def test_pages_that_are_not_the_posting_are_refused(page):
    assert d.text_from_whole_page(page, "Machine Learning Engineer") is None


def test_a_role_without_words_matches_nothing():
    assert d.text_from_whole_page(WHOLE_PAGE, "***") is None


def test_same_role_accepts_wording_changes_and_refuses_other_jobs():
    assert d.same_role("Senior AI & Machine Learning Engineer", "Senior AI / Machine Learning Engineer (Dubai)")
    assert d.same_role("", "anything")
    assert not d.same_role("Senior AI Engineer", "Careers at Acme Example")


def test_reasons_become_plain_sentences_and_unknown_codes_are_never_shown():
    assert "does not allow automated reading" in d.needs_description_summary("robots_disallowed")
    assert "is gone" in d.needs_description_summary("upstream_http_404")
    odd = d.needs_description_summary("<b>evil</b>")
    assert odd.startswith(d.NEEDS_DESCRIPTION) and "evil" not in odd
    assert d.needs_description_summary(None) == odd


def test_the_recorded_reason_survives_only_well_formed_reports():
    assert d.unavailable_reason(json.dumps({"description": {"status": "unavailable", "reason": "robots_disallowed"}})) == "robots_disallowed"
    for raw in (None, "", "{", "[]", "{}", '{"description": 5}', '{"description": {}}'):
        assert d.unavailable_reason(raw) is None


def test_hostile_text_is_scanned_in_linear_time():
    import time
    started = time.monotonic()
    d.text_from_whole_page("machine " * 1_300_000, "machine learning engineer machine learning engineer")
    d.text_from_whole_page("machine" + " _-" * 3_400_000, "machine learning engineer")
    assert time.monotonic() - started < 10

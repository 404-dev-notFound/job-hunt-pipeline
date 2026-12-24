"""Derived from the upstream scanner project (c) Santiago Fernandez de Valderrama, MIT (tests/trust-validator.test.mjs at f71ce045), reduced."""
import pytest

from jhp.security.trust import company_matches_hostname, evaluate_trust, matches_domain_list


@pytest.mark.parametrize(
    ("url", "company", "score", "flags"),
    [
        ("https://careers.acme-example.com/jobs/1", "Acme Example", 1.0, ()),
        ("https://boards.greenhouse.io/zzz/jobs/1", "Acme Example", 1.0, ()),
        ("https://bit.ly/abc", "Acme Example", 0.6, ("suspicious_domain", "company_domain_mismatch")),
        ("https://abc.tinyurl.com/x", "Acme", 0.6, ("suspicious_domain", "company_domain_mismatch")),
        ("https://totally-other.example.org/x", "Acme Widgets", 0.85, ("company_domain_mismatch",)),
        ("", "Acme", 0.6, ("missing_apply_url",)),
        (None, "Acme", 0.6, ("missing_apply_url",)),
        ("ftp://acme.example.com/x", "Acme", 0.5, ("invalid_url",)),
        ("not a url", "Acme", 0.5, ("invalid_url",)),
        ("https://societegenerale.example.com/j", "Soci\u00e9t\u00e9 G\u00e9n\u00e9rale", 1.0, ()),
        ("https://example.org/j", "\u682a\u5f0f\u4f1a\u793e\u30c6\u30b9\u30c8", 1.0, ()),
    ],
)
def test_evaluate_trust(url, company, score, flags):
    result = evaluate_trust(url, company)
    assert result.score == pytest.approx(score)
    assert result.flags == flags


def test_subdomain_matching_is_suffix_based_not_substring():
    assert matches_domain_list("a.bit.ly", ("bit.ly",))
    assert not matches_domain_list("orbit.ly", ("bit.ly",))


def test_punctuation_does_not_create_words():
    # "Smith&Jones" folds to "smithjones"; the word "smith" must not be matched on its own.
    assert not company_matches_hostname("Smith&Jones", "smithfield.example.com")

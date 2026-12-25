"""Hard checks: years, degree and leadership a posting states, against the confirmed facts. No model involved."""
import time

import pytest
from contracts.models import Requirement
from jhp.scoring.factsheet import FactSheet
from jhp.scoring.requirements import check, run_hard_checks, scan_posting, stated_in

JUNIOR = FactSheet("sheet", frozenset({1}), 6, 9, 15, "bachelor", (), 0)
SENIOR = FactSheet("sheet", frozenset({1}), 144, 0, 144, "phd", (1,), 60)
UNKNOWN = FactSheet()


def req(quote, importance="critical", tier="stated", text="x"):
    return Requirement(requirement=text, jd_quote=quote, importance=importance, evidence_tier=tier, match="yes", fact_ids=[])


def verdicts(text, sheet=JUNIOR, *reqs):
    result = run_hard_checks(reqs, text, sheet)
    return tuple(c.verdict if c else None for c in (result.experience, result.education))


@pytest.mark.parametrize(("text", "years"), [
    ("Minimum 10\u201312 years of experience in AI research", 10), ("12+ years of professional experience", 12),
    ("At least 5 years of experience", 5), ("5 to 7 yrs experience", 5), ("Minimum of 3 years experience", 3),
    ("Five (5) years of experience", 5), ("ten years' experience", 10), ("5 - 10+ years of experience", 5),
    ("experience: 4 years", 4), ("7 or more years of experience", None),
])
def test_minimum_years(text, years):
    assert [s.years for s in stated_in(text) if s.kind == "experience"] == ([years] if years else [])


@pytest.mark.parametrize("text", [
    "We have over 20 years of experience in the market.", "Our clients rely on 15 years of combined experience.",
    "You must be 18 years old with some experience.", "Experience gained within 3 years.", "A 2 years contract; experience helps.",
    "Up to 3 years of experience.", "Founded 12 years ago, an experienced company.", "Raised 1.5 years of runway, experience not needed.",
    "Experience with 100 years of climate data.",
])
def test_years_that_are_not_a_minimum(text):
    assert [s for s in scan_posting(text) if s.kind == "experience"] == []


@pytest.mark.parametrize(("text", "degree"), [
    ("Ph.D. or M.Sc. in Computer Science", "master"), ("PhD required", "phd"), ("Bachelor\u2019s or Master\u2019s degree", "bachelor"),
    ("BS/MS in CS", "bachelor"), ("MBA required", "master"), ("B.Tech or BE in Engineering", "bachelor"), ("MS in Statistics", "master"),
    ("A doctorate is required", "phd"), ("Master of Science", "master"),
])
def test_the_lowest_accepted_degree_counts(text, degree):
    assert [s.degree for s in stated_in(text) if s.kind == "education"] == [degree]


@pytest.mark.parametrize("text", ["Experience with MS Office and MS SQL", "Certified Scrum Master", "Master data management", "MUST BE ON SITE",
                                  "Strong degree of ownership"])
def test_words_that_only_look_like_degrees(text):
    assert [s for s in stated_in(text) if s.kind == "education"] == []


def test_the_reported_posting_fails_on_years_degree_and_leadership():
    text = ("Qualifications:\nPh.D. or M.Sc. in Computer Science, Engineering, or AI-related discipline.\n"
            "Minimum 10\u201312 years of experience in AI research and product development, with at least 3 years leading R&D teams or major AI projects.")
    result = run_hard_checks([req("at least 3 years leading R&D teams or major AI projects.")], text, JUNIOR)
    assert result.experience.verdict == result.education.verdict == "FAIL"
    assert "10\u201312 years" in result.experience.quote and "M.Sc." in result.education.quote
    assert result.by_requirement[0].kind == "leadership" and result.by_requirement[0].verdict == "FAIL"
    assert verdicts(text, SENIOR) == ("PASS", "PASS")


@pytest.mark.parametrize(("years", "verdict"), [(1, "PASS"), (2, "PASS"), (3, "FLAG"), (4, "FAIL"), (10, "FAIL")])
def test_the_tolerance(years, verdict):
    """15 months confirmed: 3 years is 21 months short (FLAG), 4 years is 33 months short (more than 24: FAIL)."""
    assert verdicts(f"Minimum {years} years of experience.")[0] == verdict


@pytest.mark.parametrize(("have", "verdict"), [(12, "FLAG"), (11, "FAIL"), (24, "FLAG"), (25, "PASS")])
def test_the_tolerance_boundaries_in_months(have, verdict):
    sheet = FactSheet("s", frozenset({1}), have, 0, have, "bachelor", (), 0)
    assert verdicts("Minimum 3 years of experience.", sheet)[0] == verdict


@pytest.mark.parametrize("text", [
    "Preferred: 10+ years of experience.", "10+ years of experience is a plus.", "Ideally 10+ years of experience.",
    "Nice to have:\n10+ years of experience in finance.", "Teams here have varied experience, some 10+ years.",
    "Minimum 5 years of experience, or 4 years with a graduate certificate.",
])
def test_soft_wording_flags_and_never_fails(text):
    assert verdicts(text)[0] == "FLAG"


def test_preferably_after_the_number_does_not_soften_it():
    assert verdicts("Minimum 10 years of experience, preferably in banking.")[0] == "FAIL"


@pytest.mark.parametrize(("text", "verdict"), [
    ("A Master's degree is required.", "FAIL"), ("Master's degree or equivalent experience required.", "FLAG"),
    ("Master's degree required, or 5+ years in industry.", "FLAG"), ("Master's degree preferred.", "FLAG"),
    ("PhD (or equivalent practical experience) required.", "FLAG"), ("A bachelor's degree is required, a master's degree is a plus.", "PASS"),
    ("You will work with great people.", None),
])
def test_degree_verdicts(text, verdict):
    assert verdicts(text)[1] == verdict


def test_a_quote_cut_short_by_the_model_cannot_harden_a_preference():
    text = "A Master's degree in Computer Science is preferred."
    assert verdicts(text, JUNIOR, req("Master's degree in Computer Science"))[1] == "FLAG"
    assert verdicts("A Master's degree in Computer Science.", JUNIOR, req("Master's degree in Computer Science"))[1] == "FAIL"


def test_a_quote_that_is_not_in_the_posting_checks_nothing():
    result = run_hard_checks([req("Minimum 10 years of experience")], "Python developer in Dubai.", JUNIOR)
    assert result.experience is None and result.by_requirement == (None,)


def test_silence_and_unknown_facts_never_fail():
    assert verdicts("Python developer in Dubai.") == (None, None)
    assert verdicts("Minimum 10 years of experience. A PhD is required. At least 5 years leading teams.", UNKNOWN) == ("FLAG", "FLAG")


def test_a_bare_range_the_model_marked_critical_is_checked():
    assert verdicts("Location: Dubai\n5\u201310+ Years\nPython", JUNIOR, req("5\u201310+ Years"))[0] == "FAIL"
    assert verdicts("Location: Dubai\n5\u201310+ Years\nPython", JUNIOR, req("5\u201310+ Years", "preferred"))[0] == "FLAG"


def test_leadership_years_need_leadership_facts():
    text = "At least 4+ years of experience in a Principal Engineer, Lead Engineer, or equivalent technical leadership role."
    assert check(stated_in(text)[0], JUNIOR).kind == "leadership" and check(stated_in(text)[0], JUNIOR).verdict == "FAIL"
    undated = FactSheet("s", frozenset({1}), 120, 0, 120, "phd", (1,), 0)
    assert check(stated_in(text)[0], undated).verdict == "FLAG"  # led a team, but no dates say for how long
    assert check(stated_in("8+ years of software experience and proven leadership")[0], undated).kind == "experience"


def test_a_second_number_is_an_alternative_only_after_or():
    nested = "At least 4 years of experience in data science or software engineering, including at least 2 years building ML solutions."
    assert verdicts(nested)[0] == "FAIL"
    assert verdicts("Minimum 8 years of experience with a bachelor's degree or 2 years with a PhD.")[0] == "PASS"


def test_leading_a_team_without_years_only_flags():
    text = "Requirements:\nExperience managing a team of engineers"
    assert verdicts(text)[0] == "FLAG" and verdicts(text, SENIOR)[0] == "PASS"


@pytest.mark.parametrize("chunk", ["1 ", "10-", "years ", "or ", "minimum ", "managing a ", "Master ", "M.S", " ", "(", "five ", "10 years or ", "Ph. "])
def test_hostile_repetition_is_linear(chunk):
    text = (chunk * 60_000)[:60_000]
    started = time.perf_counter()
    scan_posting(text)
    assert time.perf_counter() - started < 3

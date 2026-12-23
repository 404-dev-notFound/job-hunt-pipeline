from datetime import date, datetime, timezone

import pytest
from contracts.models import Profile
from jhp.domain.filters import (
    FilterConfig,
    apply_filters,
    config_from_profile,
    relocation_signal,
    sponsorship_signal,
    title_signals_remote,
)

NOW = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)
UAE = config_from_profile(Profile(target_titles=["machine learning engineer", "ai engineer"], target_locations=["Dubai"]))


def run(make_posting, config=UAE, policy="standard", **fields):
    return apply_filters(make_posting(**fields), config, now=NOW, policy=policy)


def test_default_posting_passes_the_uae_profile(make_posting):
    assert run(make_posting).passed


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"title": "Sales Manager"}, "skipped_title"),
        ({"location": "London, United Kingdom", "country": "GB"}, "skipped_location"),
        ({"posted_at": "2026-10-01T00:00:00Z"}, "skipped_age"),
        ({"closes_at": "2026-12-01T00:00:00Z"}, "skipped_expired"),
    ],
)
def test_single_reason_failures(make_posting, fields, reason):
    config = config_from_profile(Profile(target_titles=["machine learning engineer"], target_locations=["Dubai"],
                                         hard_filters={"max_age_days": 30}))
    result = run(make_posting, config=config, **fields)
    assert not result.passed and reason in result.reasons


def test_all_failures_are_reported(make_posting):
    result = run(make_posting, title="Sales Manager", location="Paris, France", country="FR")
    assert set(result.reasons) >= {"skipped_title", "skipped_location"}


def test_uae_first_aliases_cover_cities_and_country_code(make_posting):
    for location, country in (("Abu Dhabi", None), ("Sharjah, UAE", None), (None, "AE"), ("Dubai Internet City", None)):
        assert run(make_posting, location=location, country=country).passed, location


def test_remote_title_fallback_rescues_remote_titles_only(make_posting):
    assert run(make_posting, title="AI Engineer (Remote)", location="Berlin", country="DE").passed
    assert not run(make_posting, title="AI Engineer (Non-Remote)", location="Berlin", country="DE").passed
    assert title_signals_remote("AI Engineer - Remote")
    assert not title_signals_remote("Not remote AI engineer")


@pytest.mark.parametrize(
    ("scope", "passes"),
    [
        (None, True),  # remote, no restriction stated
        (["worldwide"], True),
        (["EMEA"], True),
        (["MENA"], True),
        (["GCC"], True),
        (["AE"], True),
        (["US"], False),
        (["US", "CA"], False),
        (["EU"], False),
        (["AMERICAS"], False),
        (["GB", "EU"], False),
        (["US", "AE"], True),
    ],
)
def test_yc_hn_remote_region_rule(make_posting, scope, passes):
    result = run(make_posting, policy="remote_ok_if_region_allows", location="Remote", country=None,
                 workplace="remote", remote_scope=scope)
    assert result.passed is passes, result.reasons
    if not passes:
        assert "skipped_location_region" in result.reasons


def test_region_rule_applies_only_to_the_region_policy_sources(make_posting):
    # The same US-only remote role from a standard source falls through to the normal location filter.
    result = run(make_posting, policy="standard", location="Remote (US)", workplace="remote", remote_scope=["US"], country=None,
                 title="Machine Learning Engineer")
    assert not result.passed and "skipped_location" in result.reasons


def test_non_remote_postings_from_region_policy_sources_use_standard_rules(make_posting):
    result = run(make_posting, policy="remote_ok_if_region_allows", location="San Francisco, CA", country="US", workplace="onsite")
    assert not result.passed


def test_block_hard_always_wins(make_posting):
    config = FilterConfig(location_allow=("dubai",), location_always_allow=("dubai",), location_block_hard=("dubai marina",))
    assert not apply_filters(make_posting(location="Dubai Marina"), config, now=NOW).passed
    assert apply_filters(make_posting(location="Dubai"), config, now=NOW).passed


@pytest.mark.parametrize(
    ("salary", "passes"),
    [
        (None, True),
        ({"min": 5000, "max": 8000, "currency": "AED", "period": "month"}, False),
        ({"min": 20000, "max": 30000, "currency": "AED", "period": "month"}, True),
        ({"min": 100, "max": 200, "currency": "USD", "period": "month"}, True),  # other currency: not comparable
    ],
)
def test_salary_floor(make_posting, salary, passes):
    config = FilterConfig(salary_min=15000, salary_currency="AED")
    assert apply_filters(make_posting(salary=salary), config, now=NOW).passed is passes


def test_workplace_filter(make_posting):
    config = FilterConfig(workplace_allow=frozenset({"remote", "hybrid"}))
    assert apply_filters(make_posting(workplace="hybrid"), config, now=NOW).passed
    assert not apply_filters(make_posting(workplace="onsite"), config, now=NOW).passed
    assert apply_filters(make_posting(workplace=None), config, now=NOW).passed
    strict = FilterConfig(workplace_allow=frozenset({"remote"}), include_unknown_workplace=False)
    assert not apply_filters(make_posting(workplace=None), strict, now=NOW).passed


@pytest.mark.parametrize(
    ("text", "signal"),
    [
        ("We offer visa sponsorship and relocation support.", "positive"),
        ("No visa sponsorship is available for this role.", "negative"),
        ("Candidates must be a citizen of the UAE.", "negative"),
        ("Python and SQL.", "none"),
    ],
)
def test_sponsorship_signal(text, signal):
    assert sponsorship_signal(text) == signal


def test_relocation_signal():
    assert relocation_signal("Relocation package included") == "offered"
    assert relocation_signal("Must relocate to Riyadh within 3 months") == "required"
    assert relocation_signal("Remote friendly") == "none"


def test_visa_filter_only_applies_when_the_user_needs_sponsorship(make_posting):
    text = "Great role. No visa sponsorship available."
    needs = config_from_profile(Profile(target_locations=["Dubai"], hard_filters={"needs_visa_sponsorship": True}))
    assert "skipped_visa" in apply_filters(make_posting(description_text=text), needs, now=NOW).reasons
    assert apply_filters(make_posting(description_text=text), UAE, now=NOW).visa_signal == "negative"
    assert apply_filters(make_posting(description_text=text), UAE, now=NOW).passed


def test_excluded_company_and_cooldown(make_posting):
    config = FilterConfig(excluded_companies=frozenset({"acme example ltd"}), cooldowns={"acme": date(2027, 1, 1)})
    result = apply_filters(make_posting(), config, company_key="acme", now=NOW)
    assert set(result.reasons) == {"skipped_excluded_company", "skipped_cooldown"}
    later = datetime(2027, 2, 1, tzinfo=timezone.utc)
    assert "skipped_cooldown" not in apply_filters(make_posting(), config, company_key="acme", now=later).reasons


def test_empty_config_passes_everything(make_posting):
    assert apply_filters(make_posting(), FilterConfig(), now=NOW).passed


# ---- review S8 and nits: cleaned text, company keys, cooldowns from the profile -----------------------------------------

def test_signals_come_from_the_cleaned_description_not_raw_text(make_posting):
    posting = make_posting(description_text="", description_html_raw="<p>No visa sponsorship is offered.</p>")
    needs = config_from_profile(Profile(target_locations=["Dubai"], hard_filters={"needs_visa_sponsorship": True}))
    assert apply_filters(posting, needs, now=NOW).visa_signal == "none"  # raw text is empty
    result = apply_filters(posting, needs, now=NOW, description="No visa sponsorship is offered.")
    assert result.visa_signal == "negative" and "skipped_visa" in result.reasons


def test_hidden_html_text_does_not_set_a_signal_in_the_ingest_path(service, engine, make_posting):
    import json
    from contracts import tables
    from sqlalchemy import select
    service.ingest(make_posting(
        description_text="", description_html_raw="<p>Python.</p><div style='display:none'>no visa sponsorship</div>"))
    with engine.connect() as conn:
        report = json.loads(conn.execute(select(tables.postings.c.guard_report)).scalar_one())
    assert report["visa_signal"] == "none"


def test_excluded_companies_match_by_company_key(make_posting):
    config = config_from_profile(Profile(target_locations=["Dubai"], excluded_companies=["Acme Example"]))
    from jhp.domain.normalize import company_key
    result = apply_filters(make_posting(company="ACME Example Ltd."), config, company_key=company_key("ACME Example Ltd."), now=NOW)
    assert "skipped_excluded_company" in result.reasons


def test_cooldowns_are_filled_from_the_profile(make_posting):
    from jhp.domain.normalize import company_key
    config = config_from_profile(Profile(target_locations=["Dubai"], hard_filters={"cooldowns": ["Acme Example Ltd: 2027-01-01", "bad entry"]}))
    result = apply_filters(make_posting(), config, company_key=company_key("Acme Example Ltd"), now=NOW)
    assert "skipped_cooldown" in result.reasons and len(config.cooldowns) == 1


# ---- re-review nits: cooldown problems are reported ------------------------------------------------------------------

def test_bad_cooldown_entries_are_reported_not_silently_dropped():
    config = config_from_profile(Profile(target_locations=["Dubai"], hard_filters={
        "cooldowns": ["Acme: 2027-01-31", ": 2027-01-31", "No date here", "Other Co: 31/01/2027"]}))
    assert list(config.cooldowns.values()) == [date(2027, 1, 31)] and len(config.cooldowns) == 1
    assert len(config.problems) == 3 and all("cooldown entry" in p for p in config.problems)
    assert "" not in config.cooldowns and not any("No date here" in p for p in config.problems)


def test_a_non_list_cooldowns_value_is_reported():
    config = config_from_profile(Profile(target_locations=["Dubai"], hard_filters={"cooldowns": "Acme: 2027-01-31"}))
    assert config.problems == ("cooldowns must be a list",) and config.cooldowns == {}


def test_ingest_logs_the_problem_once_per_posting_without_the_entry_text(service, profile, caplog, make_posting):
    profile_bad = profile.model_copy(update={"hard_filters": {"cooldowns": ["secret entry"]}})
    service._profile = lambda: profile_bad
    with caplog.at_level("WARNING"):
        service.ingest(make_posting())
    assert "cooldown entry 1" in caplog.text and "secret entry" not in caplog.text

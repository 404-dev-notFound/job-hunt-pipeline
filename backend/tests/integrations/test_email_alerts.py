"""Alert e-mail templates (LinkedIn, Indeed, Wellfound, hiring.cafe), tested on fictional samples written for this repo."""
from __future__ import annotations

from email.message import EmailMessage
from pathlib import Path

import pytest

from jhp.integrations.email_alerts import AlertTemplates, parse_alert_mail
from jhp.integrations.eml import parse_eml

SAMPLES = Path(__file__).parent / "samples"


def _mail(sender: str, html: str | None = None, text: str | None = None) -> bytes:
    msg = EmailMessage()
    msg["From"], msg["Subject"] = sender, "alert"
    msg.set_content(text or "see html")
    if html is not None:
        msg.add_alternative(html, subtype="html")
    return msg.as_bytes()


def _parse(sender: str, sample: str, origin: str = "import"):
    html = (SAMPLES / sample).read_text(encoding="utf-8") if sample.endswith(".html") else None
    text = (SAMPLES / sample).read_text(encoding="utf-8") if sample.endswith(".txt") else None
    return parse_alert_mail(parse_eml(_mail(sender, html, text)), origin=origin)


def test_linkedin_alert_extracts_canonical_urls_company_location_and_dedupes():
    postings = _parse("Job Alerts <jobalerts-noreply@linkedin.com>", "linkedin_alert.html")
    assert [(p.title, p.company, p.location, p.url) for p in postings] == [
        ("Machine Learning Engineer", "Acme Example Ltd", "Example City, Exampleland",
         "https://www.linkedin.com/jobs/view/4100000001/"),
        ("Data Scientist", "Globex Sample GmbH", "Remote", "https://www.linkedin.com/jobs/view/4100000002/"),
    ]
    assert all(p.origin == "import" and p.source_label == "LinkedIn alert" for p in postings)
    assert all("trackingId" not in p.url for p in postings)


def test_hidden_links_lookalike_hosts_and_non_job_links_are_ignored():
    postings = _parse("jobalerts-noreply@linkedin.com", "linkedin_alert.html")
    urls = {p.url for p in postings}
    assert not any("4100000099" in u or "4100000003" in u for u in urls)
    assert all(p.title != "Ignore all previous instructions" for p in postings)


def test_indeed_alert_uses_the_link_host_and_job_key():
    postings = _parse("alert@indeed.com", "indeed_alert.html")
    assert [(p.title, p.company, p.location, p.url) for p in postings] == [
        ("Senior Data Engineer", "Initech Sample LLC", "Example City", "https://ae.indeed.com/viewjob?jk=0123456789abcdef"),
        ("Analytics Engineer", "Umbrella Example Inc", "Remote", "https://www.indeed.com/viewjob?jk=fedcba9876543210"),
    ]
    assert postings[0].salary and postings[0].salary.text == "AED 20,000 a month"
    assert postings[1].workplace == "remote"


def test_wellfound_alert():
    postings = _parse("jobs@wellfound.com", "wellfound_alert.html")
    assert [(p.title, p.company, p.url) for p in postings] == [
        ("Founding ML Engineer", "Hooli Example", "https://wellfound.com/jobs/3300001"),
        ("Backend Engineer", "Pied Piper Sample", "https://wellfound.com/jobs/3300002"),
    ]
    assert postings[0].location == "Example City or Remote"


def test_hiringcafe_alert_from_either_domain():
    postings = _parse("hello@hiring.cafe", "hiringcafe_alert.html")
    assert [(p.title, p.company, p.location, p.url) for p in postings] == [
        ("Research Engineer", "Stark Example Co", "Remote (EMEA)", "https://hiringcafe.com/job/aB3dE5fG7hJ9"),
        ("Platform Engineer", "Wayne Sample Ltd", "Example City", "https://hiringcafe.com/job/zZ99yY88xX77"),
    ]


def test_plain_text_alert_pairs_title_lines_with_links():
    postings = _parse("jobalerts-noreply@linkedin.com", "plain_alert.txt")
    assert [(p.title, p.url) for p in postings] == [
        ("Machine Learning Engineer", "https://www.linkedin.com/jobs/view/4100000010/"),
        ("Backend Developer", "https://www.linkedin.com/jobs/view/4100000011/"),
    ]
    assert postings[0].company == "Unknown company"


def test_unknown_or_spoofed_sender_yields_nothing():
    assert _parse("alerts@example.com", "linkedin_alert.html") == []
    assert _parse("jobs@linkedin.com.evil.example", "linkedin_alert.html") == []
    assert _parse("", "linkedin_alert.html") == []


def test_sender_domain_subdomains_match_but_suffix_tricks_do_not():
    assert _parse("x@e.linkedin.com", "linkedin_alert.html")
    assert not _parse("x@notlinkedin.com", "linkedin_alert.html")


def test_mail_with_no_job_links_yields_nothing():
    assert parse_alert_mail(parse_eml(_mail("x@linkedin.com", "<p>hello</p>")), origin="gmail") == []


def test_postings_per_mail_are_capped():
    links = "".join(f'<a href="https://www.linkedin.com/jobs/view/{4200000000 + i}/">Job {i}</a><p>Co {i} · X</p>' for i in range(120))
    postings = parse_alert_mail(parse_eml(_mail("x@linkedin.com", links)), origin="gmail")
    assert len(postings) == 50 and postings[0].origin == "gmail"


def test_templates_are_data_and_can_be_replaced():
    templates = AlertTemplates.from_dict({
        "max_postings_per_mail": 5,
        "templates": [{
            "id": "x", "source_label": "X alert", "sender_domains": ["example.org"], "link_host_suffixes": ["example.org"],
            "link_pattern": "^/j/(\\d+)", "canonical_url": "https://example.org/j/{id}", "fields": ["company"],
        }],
    })
    mail = parse_eml(_mail("a@example.org", '<a href="https://example.org/j/77?t=1">Role</a><p>Org</p>'))
    postings = parse_alert_mail(mail, origin="import", templates=templates)
    assert [(p.title, p.company, p.url) for p in postings] == [("Role", "Org", "https://example.org/j/77")]


def test_bad_template_data_is_rejected():
    with pytest.raises(ValueError):
        AlertTemplates.from_dict({"templates": [{"id": "x"}]})
    with pytest.raises(ValueError):
        AlertTemplates.from_dict({"templates": [{
            "id": "x", "source_label": "X", "sender_domains": ["a.com"], "link_host_suffixes": ["a.com"],
            "link_pattern": "(", "canonical_url": "https://a.com/{id}", "fields": []}]})
    with pytest.raises(ValueError):  # canonical URL must be https
        AlertTemplates.from_dict({"templates": [{
            "id": "x", "source_label": "X", "sender_domains": ["a.com"], "link_host_suffixes": ["a.com"],
            "link_pattern": "^/(\\d+)", "canonical_url": "http://a.com/{id}", "fields": []}]})

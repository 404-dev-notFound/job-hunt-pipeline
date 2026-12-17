import re
from html import unescape
from pathlib import Path
from urllib.parse import parse_qs, urlparse, urlsplit

from launch_page import SENDER, gmail_compose_url, write_launch_page


def job(**overrides):
    base = {
        "job_id": "JOB-0001", "company": "Acme AI", "role": "AI Engineer", "score": 4.4,
        "fit_summary": "Strong LLM match", "gaps": "No Kubernetes in prod", "visa_note": "UAE employer",
        "url": "https://linkedin.com/jobs/view/1", "apply_url": "https://acme.ai/apply/1",
        "cv_path": "", "cv_flag": "tailored", "linkedin_name": "Jane Doe", "linkedin_title": "Head of AI",
        "linkedin_url": "https://linkedin.com/in/jane", "linkedin_note": "Hi Jane, applied to AI Engineer.",
    }
    base.update(overrides)
    return base


def contact(**overrides):
    base = {"name": "Bo Li", "title": "CTO", "email": "bo@acme.ai",
            "email_subject": "AI Engineer role", "email_body": "Hi Bo,\nR&D #1 at 100%"}
    base.update(overrides)
    return base


def test_compose_url_round_trips_special_characters():
    body = "Line one\nR&D #1 at 100% ?=&"
    url = gmail_compose_url("bo@acme.ai", "Hi & welcome", body)
    q = parse_qs(urlparse(url).query)
    assert q["body"][0] == body
    assert q["su"][0] == "Hi & welcome"
    assert q["to"][0] == "bo@acme.ai"
    assert q["authuser"][0] == SENDER == "jane.doe@example.com"
    assert q["view"][0] == "cm"
    assert url.startswith("https://mail.google.com/mail/?")


def test_compose_url_too_long_returns_none():
    assert gmail_compose_url("bo@acme.ai", "s", "x" * 3000) is None


def test_launch_page_has_all_actions(tmp_path):
    path = write_launch_page(job(cv_path=str(tmp_path / "cv.pdf")), [contact()], str(tmp_path))
    html = Path(path).read_text(encoding="utf-8")
    assert Path(path).name == "launch.html"
    assert "https://acme.ai/apply/1" in html
    assert "Open CV" in html
    assert "https://linkedin.com/in/jane" in html
    assert "Copy note" in html
    assert "Compose email to Bo Li" in html
    hrefs = [urlsplit(unescape(h)) for h in re.findall(r'href="([^"]*)"', html)]
    compose = [u for u in hrefs if u.scheme == "https" and u.hostname == "mail.google.com" and u.path == "/mail/"]
    assert len(compose) == 1 and parse_qs(compose[0].query)["to"] == ["bo@acme.ai"]


def test_launch_page_falls_back_to_copy_for_long_email(tmp_path):
    path = write_launch_page(job(), [contact(email_body="x" * 3000)], str(tmp_path))
    html = Path(path).read_text(encoding="utf-8")
    assert "Copy email" in html
    assert "su=" in html


def test_launch_page_escapes_html(tmp_path):
    path = write_launch_page(job(company="<script>alert(1)</script>"), [], str(tmp_path))
    html = Path(path).read_text(encoding="utf-8")
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html


def test_launch_page_includes_answers(tmp_path):
    (tmp_path / "answers.md").write_text("## Why us?\nBecause.\n\n## Notice period\nImmediate.", encoding="utf-8")
    html = Path(write_launch_page(job(), [], str(tmp_path))).read_text(encoding="utf-8")
    assert "Why us?" in html and "Immediate." in html


def test_launch_page_without_linkedin_or_apply_url(tmp_path):
    html = Path(write_launch_page(job(linkedin_url="", apply_url=""), [], str(tmp_path))).read_text(encoding="utf-8")
    assert "https://linkedin.com/jobs/view/1" in html
    assert "No LinkedIn contact found" in html


def test_non_http_urls_are_dropped(tmp_path):
    html = Path(write_launch_page(job(apply_url="javascript:alert(1)", url="javascript:x",
                                      linkedin_url="javascript:y"), [], str(tmp_path))).read_text(encoding="utf-8")
    assert "javascript:" not in html

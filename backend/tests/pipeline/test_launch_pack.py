import base64
import hashlib

from jhp.pipeline.launch_pack import build_launch_html, safe_https_url
from jhp.pipeline.ports import ContactView, JobView


def job(**kw):
    base = dict(job_id="J-0001", status="Queued", company="Acme Example", role="ML Engineer", location="Dubai",
                url="https://jobs.example.com/1", apply_url="https://jobs.example.com/1/apply", score_5=4.4,
                fit_summary="Strong fit", gaps="none", visa_note="visa ok", cv_flag="tailored", folder=None,
                prepared_at=None)
    base.update(kw)
    return JobView(**base)


def contact(**kw):
    base = dict(id=1, name="Pat Example", title="Head of AI", email="pat@example.com",
                linkedin_url="https://linkedin.example.com/in/pat", email_subject="ML role", email_body="Hello",
                credit_used=1)
    base.update(kw)
    return ContactView(**base)


def test_apply_button_prefers_apply_url_and_page_never_submits_anything():
    html = build_launch_html(job(), [], None, None)
    assert 'href="https://jobs.example.com/1/apply"' in html
    assert "Open application" in html
    assert "<form" not in html.lower() and "fetch(" not in html and "XMLHttpRequest" not in html


def test_hostile_text_is_escaped_everywhere():
    evil = '<script>alert(1)</script>"><img src=x onerror=alert(1)>'
    html = build_launch_html(job(role=evil, company=evil, fit_summary=evil, gaps=evil, visa_note=evil),
                             [contact(name=evil, title=evil, email_body=evil)], evil, None)
    assert "<script>alert(1)" not in html and "<img src=x" not in html
    assert html.count("<script>") == 1  # only the static copy-button script


def test_only_https_links_become_clickable():
    assert safe_https_url("javascript:alert(1)") == ""
    assert safe_https_url("http://jobs.example.com/1") == ""
    assert safe_https_url("file:///etc/passwd") == ""
    assert safe_https_url("https://jobs.example.com/1") == "https://jobs.example.com/1"
    html = build_launch_html(job(apply_url="javascript:alert(1)", url="http://insecure.example.com"), [], None, None)
    assert "javascript:" not in html and "No application link" in html


def test_csp_pins_the_inline_script_hash():
    html = build_launch_html(job(), [], None, None)
    script = html.split("<script>", 1)[1].split("</script", 1)[0]
    digest = base64.b64encode(hashlib.sha256(script.encode("utf-8")).digest()).decode("ascii")
    assert f"script-src 'sha256-{digest}'" in html
    assert "default-src 'none'" in html


def test_contacts_get_a_gmail_compose_link_or_a_copy_box_when_too_long():
    short = build_launch_html(job(), [contact()], None, None)
    assert "https://mail.google.com/mail/?" in short and "Compose email to Pat Example" in short
    long_body = "word " * 600
    long = build_launch_html(job(), [contact(email_body=long_body)], None, None)
    assert "Copy email" in long and long_body.strip() not in long.split("<textarea", 1)[0]


def test_contact_without_valid_email_gets_no_compose_link():
    html = build_launch_html(job(), [contact(email="not-an-email")], None, None)
    assert "mail.google.com" not in html


def test_answers_become_copy_boxes_and_cv_link_is_relative():
    html = build_launch_html(job(), [], "## Why us\nBecause.\n\n## Notice period\nImmediate.", "cv_tailored.pdf")
    assert "Why us" in html and "Because." in html and html.count("data-copy=") == 2
    assert 'href="cv_tailored.pdf"' in html


def test_cv_flag_other_than_tailored_is_shown():
    assert "base_used" in build_launch_html(job(cv_flag="base_used"), [], None, None)


def test_score_missing_renders_dash():
    assert "Score <span class=\"score\">-</span>" in build_launch_html(job(score_5=None), [], None, None)

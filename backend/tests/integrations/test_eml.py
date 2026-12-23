"""Hardened .eml parsing: bounded, iterative, text and html bodies only, nothing executed or recursed into."""
from __future__ import annotations

import base64
from email.message import EmailMessage

import pytest

from jhp.integrations.eml import EmlRejected, MAX_EML_BYTES, MAX_PARTS, parse_eml


def _mail(text: str | None = "plain body", html: str | None = None, sender: str = "Alerts <alerts@example.com>",
          subject: str = "3 new jobs") -> bytes:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender, "me@example.org", subject
    if text is not None:
        msg.set_content(text)
    if html is not None:
        msg.add_alternative(html, subtype="html")
    return msg.as_bytes()


def test_parses_sender_subject_text_and_html_as_text():
    parsed = parse_eml(_mail(text="Hello", html="<p>Hi <b>there</b></p><script>x()</script>"))
    assert parsed.sender == "alerts@example.com" and parsed.subject == "3 new jobs"
    assert parsed.text.strip() == "Hello"
    assert "x()" not in parsed.html_text and "Hi there" in parsed.html_text
    assert "<p>" in parsed.html_raw  # raw html is kept only for anchor extraction by the template parser


def test_attachments_and_nested_messages_are_ignored():
    inner = _mail(text="inner secret")
    msg = EmailMessage()
    msg["From"] = "a@example.com"
    msg.set_content("outer")
    msg.add_attachment(inner, maintype="message", subtype="rfc822")
    msg.add_attachment(b"MZ\x90\x00", maintype="application", subtype="octet-stream", filename="x.exe")
    msg.add_attachment("<p>attached</p>", subtype="html", filename="note.html")
    parsed = parse_eml(msg.as_bytes())
    assert "inner secret" not in parsed.text and "attached" not in parsed.html_text and "outer" in parsed.text


def test_oversize_file_rejected_before_parsing():
    with pytest.raises(EmlRejected, match="too large"):
        parse_eml(b"From: a@example.com\r\n\r\n" + b"x" * (MAX_EML_BYTES + 1))


def test_deeply_nested_multipart_is_rejected_not_recursed():
    depth = 400
    lines = ["From: a@example.com", "Subject: bomb", "MIME-Version: 1.0"]
    for level in range(depth):
        lines += [f'Content-Type: multipart/mixed; boundary="b{level}"', "", f"--b{level}"]
    lines += ["Content-Type: text/plain", "", "deep"]
    data = "\r\n".join(lines).encode()
    try:
        parsed = parse_eml(data)
    except EmlRejected:
        return
    assert "deep" not in parsed.text  # beyond the depth limit nothing is read


def test_part_count_is_capped():
    parts = "".join(f"--B\r\nContent-Type: text/plain\r\n\r\npart{i}\r\n" for i in range(MAX_PARTS * 3))
    data = ("From: a@example.com\r\nMIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary=B\r\n\r\n" + parts + "--B--\r\n").encode()
    parsed = parse_eml(data)
    assert f"part{MAX_PARTS * 2}" not in parsed.text


def test_decoded_body_is_capped():
    body = base64.b64encode(b"A" * 3_000_000).decode()
    data = ("From: a@example.com\r\nMIME-Version: 1.0\r\nContent-Type: text/plain\r\nContent-Transfer-Encoding: base64\r\n\r\n" + body).encode()
    assert len(parse_eml(data).text) <= 1_000_000


def test_bad_charset_and_header_injection_do_not_raise():
    data = (b"From: a@example.com\r\nSubject: =?bogus-charset?q?x=00y?=\r\nContent-Type: text/plain; charset=nonsense\r\n\r\n\xff\xfe body")
    parsed = parse_eml(data)
    assert isinstance(parsed.text, str) and "\n" not in parsed.subject


def test_sender_is_the_bare_lowercase_address():
    assert parse_eml(_mail(sender='"Evil <x@evil.example>" <Jobs@Example.COM>')).sender == "jobs@example.com"
    assert parse_eml(_mail(sender="not an address")).sender == ""


def _nested(levels: int, deepest_text: str) -> bytes:
    lines = ["From: a@example.com", "MIME-Version: 1.0"]
    for level in range(levels):
        lines += [f'Content-Type: multipart/mixed; boundary="b{level}"', "", f"--b{level}"]
    lines += ["Content-Type: text/plain", "", deepest_text]
    for level in reversed(range(levels)):
        lines += ["", f"--b{level}--"]
    return "\r\n".join(lines).encode()


def test_nesting_deeper_than_the_limit_is_not_read_but_shallow_nesting_is():
    from jhp.integrations.eml import MAX_DEPTH

    assert "SHALLOW" in parse_eml(_nested(MAX_DEPTH - 1, "SHALLOW")).text
    assert "TOO-DEEP" not in parse_eml(_nested(MAX_DEPTH + 3, "TOO-DEEP")).text

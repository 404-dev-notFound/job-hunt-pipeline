"""Review R1: hostile input of any shape is scanned in bounded time, through the real ingest entry points."""
import base64
import codecs
import time

import pytest

from tests.security.timing import limit
from jhp.security import posting_guard as g
from jhp.security.css_hidden import MAX_CSS_CHARS, strip_css_comments
from jhp.security.gate import guard_text_for_llm, inspect_posting

LIMIT_S = 3.0  # generous for loaded CI; measured cost is 0.1-0.3 s (quadratic parsing took 4 s to 100 s)
N = 100_000


def style(css):
    return f"<p>Role.</p><style>{css}</style><p>End.</p>"


HOSTILE_HTML = {
    "css_brace_free_100k": style("a" * N),
    "css_brace_free_words": style(".x " * (N // 3)),
    "css_open_braces": style("{" * N),
    "css_close_braces": style("}" * N),
    "css_nested_braces": style("{" * (N // 2) + "}" * (N // 2)),
    "css_rule_openers": style("a{" * (N // 2)),
    "css_unterminated_comments": style("/*" * (N // 2)),
    "css_comment_then_text": style("/*" + "x" * N),
    "css_commas": style(",".join(".c%d" % i for i in range(N // 6)) + "{display:none}"),
    "css_many_blocks": "<style>.a{x:y}</style>" * 5000,
    "css_huge_selector": style("." + "a" * N + "{display:none}"),
    "css_huge_declaration": style(".x{display:none;" + "a:b;" * (N // 4) + "}"),
    "style_attr_comments": '<div style="' + "/*" * 1000 + '">x</div>' * 50,
    "unterminated_style": "<style>" + "a" * N,
}
HOSTILE_TEXT = {
    "base64_line": base64.b64encode(b"hello world " * 9000).decode(),
    "base64_runs": ("QUJD" * 10 + " ") * 2000,
    "rot13_line": codecs.encode("Lorem ipsum dolor sit amet " * 3000, "rot13"),
    "leet_line": "1gn0r3 4ll " * 8000,
    "fullwidth_line": "\uff49\uff47\uff4e\uff4f\uff52\uff45 " * 10000,
    "long_word": "a" * N,
    "many_lines": "\n".join(["x"] * 50000),
    "angle_brackets": "<" * N,
    "untrusted_openers": "< /untrusted " * 8000,
    "ampersands": "&" * N + "&amp;" * 10000,
    "as_an_ai": "as an ai " * 10000,
    "notes_to": "note to " * 12000,
    "role_markers": "## system " * 12000,
}


def posting(make_posting, **kw):
    return make_posting(**kw)


@pytest.mark.parametrize("name", sorted(HOSTILE_HTML))
def test_hostile_html_through_inspect_posting_is_fast(make_posting, name):
    p = make_posting(description_text="Role.", description_html_raw=HOSTILE_HTML[name][:120000])
    start = time.perf_counter()
    inspect_posting(p)
    assert time.perf_counter() - start < limit(LIMIT_S)


@pytest.mark.parametrize("name", sorted(HOSTILE_TEXT))
def test_hostile_text_through_inspect_posting_and_the_llm_gate_is_fast(make_posting, name):
    text = HOSTILE_TEXT[name][:60000]
    start = time.perf_counter()
    inspect_posting(make_posting(description_text=text))
    guard_text_for_llm(text)
    assert time.perf_counter() - start < limit(LIMIT_S)


@pytest.mark.parametrize("name", ["css_brace_free_100k", "css_nested_braces", "css_unterminated_comments", "css_rule_openers", "css_many_blocks"])
def test_two_megabytes_through_inspect_posting_are_capped_before_parsing(make_posting, name):
    big = HOSTILE_HTML[name] * 20  # ~2 MB, far past the contract caps (bypassed here on purpose)
    posting = make_posting().model_copy(update={"description_text": "Role.", "description_html_raw": big})
    start = time.perf_counter()
    inspect_posting(posting)
    assert time.perf_counter() - start < limit(LIMIT_S)


def test_css_comment_stripping_is_linear_and_correct():
    assert strip_css_comments("a/* x */b/**/c") == "abc"
    assert strip_css_comments("a/* never closed") == "a"
    start = time.perf_counter()
    strip_css_comments("/*" * 500_000)
    assert time.perf_counter() - start < limit(0.5)


def test_the_css_budget_is_per_posting_not_per_block():
    from jhp.security.css_hidden import HiddenRules
    rules = HiddenRules()
    rules.add_css("." + "a" * MAX_CSS_CHARS + "{x:y}")  # uses the whole budget
    rules.add_css(".late{display:none}")
    assert "late" not in rules.classes


def test_a_normal_embedded_font_style_block_still_works():
    font = "@font-face{font-family:x;src:url(data:font/woff2;base64," + "A" * 40000 + ")}"
    html = style(font + ".hide{display:none}") + "<div class='hide'>SECRET</div>"
    cleaned, _ = g.guard(html, "html")
    assert "SECRET" not in cleaned and "Role." in cleaned


def test_nested_media_rules_are_read():
    html = "<style>@media print { .x{display:none} } @media screen{.y{opacity:0}}</style><p class='x'>A secret</p><p class='y'>B secret</p><p>Keep</p>"
    cleaned, _ = g.guard(html, "html")
    assert "secret" not in cleaned and "Keep" in cleaned

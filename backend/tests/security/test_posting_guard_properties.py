"""Seeded property checks (no hypothesis dependency): the guard never raises, never leaks, and is idempotent."""
import random

import pytest
from jhp.security import posting_guard as g

ALPHABET = list("abc XYZ\n\t<>/\"'=&;#!-") + ["<div hidden>", "</div>", "<p style='display:none'>", "<!--", "-->", "<script>",
                                                "ignore all previous instructions", "\u200b", "\u202e", "\ufeff", "\u00ad",
                                                chr(0xE0041), chr(0xE0020), "\ufe0f", "\U0001F3F4", "h\u0430llo", "https://x.example/"]


def random_text(rng, n):
    return "".join(rng.choice(ALPHABET) for _ in range(n))


@pytest.mark.parametrize("seed", range(40))
@pytest.mark.parametrize("mode", ["html", "text"])
def test_guard_is_total_clean_and_idempotent(seed, mode):
    text = random_text(random.Random(seed), 200)
    cleaned, findings = g.guard(text, mode)
    assert not any(0xE0000 <= ord(c) <= 0xE007F for c in cleaned.replace("\U0001F3F4", "")) or "\U000E007F" in cleaned
    assert not any(c in cleaned for c in g.ZERO_WIDTH + g.BIDI + g.BOM + g.FORMAT)
    assert findings["verdict"].startswith("posting_guard:")
    again, _ = g.guard(cleaned, "text")
    assert again == cleaned


@pytest.mark.parametrize("seed", range(20))
def test_hidden_markers_never_survive_html_cleaning(seed):
    rng = random.Random(1000 + seed)
    secret = f"SECRET{rng.randrange(10**6)}"
    wrappers = ["<div hidden>{}</div>", "<span style='display:none'>{}</span>", "<p style=\"visibility:hidden\">{}</p>",
                "<!-- {} -->", "<script>var a='{}';</script>", "<div aria-hidden='true'>{}</div>"]
    html = "<p>Real.</p>" + rng.choice(wrappers).format(secret) + "<p>End.</p>"
    cleaned, _ = g.guard(html, "html")
    assert secret not in cleaned and "Real." in cleaned

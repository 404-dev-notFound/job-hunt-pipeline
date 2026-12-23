"""Review S1: hiding tricks a browser honours that the first guard version showed to the model."""
import pytest

from tests.security.timing import limit
from jhp.security import posting_guard as g
from jhp.security.css_hidden import style_hides, unescape_css

HIDING = [
    "display:none", "visibility:hidden", "d\\69splay:none", "d\\000069splay: none", "opacity:.0", "opacity:0.001", "opacity: 0%",
    "opacity:0 !important", "font-size:1px", "font-size:0", "font-size:0.5pt", "color:transparent", "color:rgba(0,0,0,0)",
    "color: #fff; background-color: #ffffff", "color:white;background:white", "transform:scale(0)", "transform: scale(0,0)",
    "left:-999px", "top:-9999em", "margin-left:-9999px", "text-indent:-9999px", "position:absolute;width:1px;height:1px;overflow:hidden",
    "height:0;overflow:hidden", "clip:rect(0,0,0,0)", "clip-path:inset(100%)", "display:block;display:none",
]
VISIBLE = [
    "opacity:.5", "opacity:0.5", "opacity:1", "font-size:12px", "font-size:1em", "color:#fff", "color:white", "color:black;background:white",
    "background-color:transparent", "border-color:transparent", "--opacity:0", "--display:none", "stroke-opacity:0",
    "transform:scale(1)", "transform:scale(0.5)", "left:-10px", "margin-left:-20px", "overflow:hidden", "height:0", "width:2px;overflow:hidden",
    "display:none;display:block", "", "color:rgba(0,0,0,0.5)",
]


@pytest.mark.parametrize("style", HIDING)
def test_hiding_styles_are_detected(style):
    assert style_hides(style), style


@pytest.mark.parametrize("style", VISIBLE)
def test_ordinary_styles_are_not_hiding(style):
    assert not style_hides(style), style


def test_css_escapes_decode():
    assert unescape_css("d\\69splay:none") == "display:none" and unescape_css("\\64 isplay") == "display"


@pytest.mark.parametrize("style", HIDING)
def test_hidden_text_never_reaches_the_cleaned_html(style):
    html = f'<p>Real.</p><div style="{style}">SECRET payload</div><p>End.</p>'
    text, findings = g.guard(html, "html")
    assert "SECRET" not in text and "Real." in text and "End." in text
    assert findings["hidden_blocks"]


def test_the_first_duplicate_style_attribute_wins_like_a_browser():
    html = '<p>Real.</p><div style="display:none" style="color:red">SECRET payload</div>'
    assert "SECRET" not in g.guard(html, "html")[0]
    visible = '<p>Real.</p><div style="color:red" style="display:none">Seen text</div>'
    assert "Seen text" in g.guard(visible, "html")[0]


@pytest.mark.parametrize("css", [".x{display:none}", ".a,.x{opacity:0}", "#x{visibility:hidden}", "span{font-size:0}",
                                 ".x { d\\69splay : none }", "/* c */ .x{left:-9999px}"])
def test_class_id_and_tag_rules_in_a_style_block_hide_content(css):
    html = f'<style>{css}</style><p>Real.</p><div class="x" id="x"><span>SECRET payload</span></div><p>End.</p>'
    text, _ = g.guard(html, "html")
    assert "SECRET" not in text and "Real." in text and "End." in text


def test_style_block_rules_for_other_classes_do_not_hide():
    html = "<style>.x{display:none}</style><p class='y'>Visible text.</p>"
    assert "Visible text." in g.guard(html, "html")[0]


def test_many_style_rules_stay_bounded():
    import time
    css = "".join(f".c{i}{{display:none}}" for i in range(5000))
    start = time.perf_counter()
    g.guard(f"<style>{css}</style><p>x</p>", "html")
    assert time.perf_counter() - start < limit(3)


# ---- re-review S-d: more hiding tricks, compound selectors, and no new false positives -----------------------------------

MORE_HIDING = [
    "color:#fefefe;background:#ffffff", "color:rgb(250,250,250);background-color:rgb(255,255,255)", "color:#123456;background-color:#123456",
    "color:red;background:red", "opacity:0.1", "opacity:10%", "filter:opacity(0)", "filter:opacity(0%) blur(1px)", "font-size:3px",
    "font-size:0.2rem", "font-size:2pt", "transform:scale(0.01)", "transform:scale(0.005,0.005)", "transform:translateX(-5000px)",
    "transform: translate(6000px, 0)", "left:5000px", "right:-9999px", "top:-5000px", "position:absolute;left:99999px",
    "text-indent:100%;overflow:hidden;white-space:nowrap", "clip-path:circle(0)", "clip-path:circle(0 at 50% 50%)",
    "clip-path:polygon(0 0,0 0,0 0)", "clip-path:inset(50%)", "content-visibility:hidden",
]
MORE_VISIBLE = [
    "color:#fff", "color:#ffffff;background:#000", "color:white;background:navy", "color:#fff;background-color:#0a2540", "opacity:0.8",
    "opacity:15%", "filter:blur(2px)", "filter:opacity(0.8)", "font-size:0.8rem", "font-size:4px", "transform:scale(0.9)",
    "transform:translateX(-20px)", "transform:translate(100px,0)", "left:2000px", "text-indent:2em", "text-indent:100%",
    "clip-path:circle(50%)", "clip-path:polygon(0 0,100% 0,100% 100%)", "content-visibility:auto", "color:red;background:blue",
]


@pytest.mark.parametrize("style", MORE_HIDING)
def test_more_hiding_styles_are_detected(style):
    assert style_hides(style), style


@pytest.mark.parametrize("style", MORE_VISIBLE)
def test_dark_banners_and_ordinary_effects_are_not_flagged(style):
    assert not style_hides(style), style


@pytest.mark.parametrize("css", [
    "span.x{display:none}", "div .x{display:none}", "ul > li.x{opacity:0}", ".a .b .x{visibility:hidden}", "p.x:hover{display:none}",
    "[data-h]{display:none}", "div[data-h='1']{display:none}", ".x:not(.y){display:none}", "section #x{display:none}",
])
def test_compound_selectors_hide_conservatively(css):
    html = f"<style>{css}</style><p>Real.</p><div class='x a b' id='x' data-h='1'><b>SECRET payload</b></div><p>End.</p>"
    text, _ = g.guard(html, "html")
    assert "SECRET" not in text and "Real." in text and "End." in text


def test_a_hiding_rule_does_not_hide_unrelated_elements():
    html = "<style>span.x{display:none}</style><div class='y' id='z'>Visible text</div>"
    assert "Visible text" in g.guard(html, "html")[0]

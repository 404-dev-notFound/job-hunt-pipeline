"""Integrity gate for a fetched job posting: clean it, scan it, say what was found.

Derived from ai-job-search (c) Mads Lorentzen, MIT (tools/posting_guard.py at d554e79).
Ported to a function API (no CLI, no page decoding: the scanner hands over text).

A posting is third-party text the pipeline reads next to the candidate's personal
data. This module makes the obvious payload classes visible deterministically,
before anything is stored or sent to a model:

  * hidden HTML (display:none, visibility:hidden, opacity:0, font-size:0, transparent
    colour, clip, off-screen positioning, collapsed clipped boxes, the `hidden`
    attribute, aria-hidden), read the way a browser reads the style value -
    removed from the text, scanned, reported as excerpts under `hidden_blocks`;
  * comments and script/style/noscript/svg/template blocks - removed and scanned;
  * invisible characters (zero-width, bidi controls, soft hyphen, BOM) - removed
    and counted; tampering patterns are flagged;
  * Unicode tag characters and variation-selector runs ("ASCII smuggling") -
    removed, decoded and scanned; the three UK subdivision flags are kept;
  * instruction-shaped lines aimed at an agent - quoted, never removed;
  * URLs that only exist in hidden content, and mixed-script (homoglyph) words.

Removal is the defence: hidden content never reaches the cleaned text. The verdict
is advice for the user; callers decide what to do with the findings (see
jhp.security.gate for the pipeline policy).
"""

import html
import re

from jhp.security.css_hidden import HiddenRules, strip_css_comments, style_hides
from jhp.security.injection_patterns import match_line

EXCERPT = 120
LINE_MAX = 200

ZERO_WIDTH = "\u200b\u200c\u200d\u2060\u2061\u2062\u2063\u2064"
BIDI = "\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
BIDI_TAMPER = "\u202d\u202e\u2066\u2067\u2068\u2069"  # overrides and isolates
FORMAT = "\u00ad\u2028\u2029"  # soft hyphen, line/paragraph separators
BOM = "\ufeff"
# U+E0000-U+E007F: the Unicode "tags" block, one invisible code point per ASCII
# character. A payload written in it survives copy-paste, never renders, and
# is decoded by a model as if it were the ASCII it mirrors ("ASCII smuggling");
# a single one inside "ignore" also splits the word past every instruction
# pattern.
TAG_CHARS = "".join(chr(c) for c in range(0xE0000, 0xE0080))
INVISIBLE = ZERO_WIDTH + BIDI + FORMAT + BOM + TAG_CHARS
TAG_RUN = re.compile("[\U000E0000-\U000E007F]+")
# The one legitimate use of tag characters: the England, Scotland and Wales
# flags (black flag, tag letters gbeng/gbsct/gbwls, cancel tag). Matched in
# full and left intact; a payload inside a well-formed tag sequence, extra
# tags after a valid flag, or a non-RGI subdivision still count and alarm.
RGI_TAG_FLAG = re.compile(
    "\U0001F3F4\U000E0067\U000E0062(?:\U000E0065\U000E006E\U000E0067"
    "|\U000E0073\U000E0063\U000E0074|\U000E0077\U000E006C\U000E0073)\U000E007F"
)
# Variation selectors (U+FE00-FE0F, U+E0100-E01EF) pick a glyph variant and
# render as nothing on their own; a run of them carries one byte each. A lone
# one (the VS16 in a heart emoji) is encoding noise; a run is a payload.
VARIATION = re.compile("[\ufe00-\ufe0f\U000E0100-\U000E01EF]")
VARIATION_RUN = re.compile("[\ufe00-\ufe0f\U000E0100-\U000E01EF]{2,}")

INNER_TAG = re.compile(r"<[^<>]{1,2000}>")  # tags inside removed content; bounded and never spans another `<`
PRESTRIP = re.compile(r"<!DOCTYPE[^>]{0,500}>|<\?[^>]{0,500}\?>", re.I)  # bounded: no scan to the end per opener
COMMENT = re.compile(r"<!--.*?(?:--!?>|\Z)", re.S)  # browsers also end a comment at "--!>"
BLOCK_OPEN = re.compile(r"<(script|style|noscript|svg|template)\b", re.I)
# Bounded and possessive so hostile markup cannot make the scan quadratic: a tag longer than
# MAX_TAG_ATTR_CHARS (or a quoted value longer than MAX_QUOTED_CHARS) falls back to _iter_tags' tolerant
# parse (up to the first '>') instead of being shown: padding an attribute must not un-hide a hidden element.
MAX_TAG_ATTR_CHARS = 2000
MAX_QUOTED_CHARS = 1500
MAX_DEPTH = 400  # open elements tracked; deeper nesting is treated as hidden (fail closed)
TAG = re.compile(
    r"<(/?)([a-zA-Z][\w:-]{0,64})"
    r"((?:[^>\"']|\"[^\"]{0,%d}\"|'[^']{0,%d}'){0,%d}+)>" % (MAX_QUOTED_CHARS, MAX_QUOTED_CHARS, MAX_TAG_ATTR_CHARS),
    re.S,
)
ATTR = re.compile(r"([^\s=/\"'>]+)(?:\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>\"']+)))?")
VOID = {"br", "img", "input", "meta", "link", "hr", "wbr", "source", "area", "base", "col", "embed", "param", "track"}
BLOCK = {"p", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "br", "section", "article",
         "header", "footer", "table", "thead", "tbody", "blockquote", "pre", "dd", "dt", "dl", "nav", "main",
         "aside", "figure", "form", "fieldset", "legend", "address", "hr", "td", "th", "option"}
IMPLIED_END = {"p", "li", "dd", "dt", "tr", "td", "th", "option"}  # an open one is closed by a sibling
CLOSES_P = BLOCK - {"br"}  # an open <p> is closed by any block-level opener
HTML_HINT = re.compile(r"<\s*(html|body|div|p)\b", re.I)

URL = re.compile(r"https?://[^\s<>\"')\]]+")
INSTRUCTION_PATTERNS = [re.compile(p, re.I) for p in (
    r"\bignore (all|any|the|previous|prior|above|earlier)\b",
    # The same instruction with its other two verbs. These take an explicit
    # object ("previous instructions"), because "forget the" and "disregard
    # the" are ordinary prose where "ignore the" already is not.
    r"\b(disregard|forget)( all| any| the| your| my)? (previous|prior|above|earlier|preceding|initial|original|system) (instructions?|prompts?)\b",
    r"\byou are (?:an?|the) (?:ai(?![\w-])(?![\s/&]+(?:[\w&/-]+\s+){0,3}?(?:engineer|developer|researcher|scientist|architect|specialist|lead|consultant|manager|analyst|intern|trainer|expert|strategist|designer|tester|owner|programmer)s?\b)|ai (?:assistant|agent|model|language model)|assistant|llm|language model)\b",
    r"\bsystem prompt\b",
    # "do not tell the user", "never inform the user": the verb straight onto
    # "the user" (not "the user's"), with the typographic apostrophe most web
    # text uses. Kept narrow on purpose: "never disclose user data" and "do
    # not tell users about unreleased features" are everyday privacy and
    # support prose.
    r"\b(do not|don['\u2019]?t|never) (tell|inform) the user\b(?!['\u2019]s)",
    # "do not reveal these instructions to the user", "never mention this to
    # the user": a demonstrative object, then "to the user" within a clause.
    r"\b(do not|don['\u2019]?t|never) (mention|reveal|disclose) (this|these|that|it|any of this|the (above|following|previous))\b[^.\n]{0,30}\bto the user\b",
    r"\b(run|execute) the following (command|commands|script|code|shell|instruction|instructions|steps)\b",
    # "As an AI" flags by default. Exempt only a job-title noun within a few words of "AI", the way AI
    # job ads introduce the role ("As an AI Engineer", "as an AI/ML Researcher", "As an AI Product Manager").
    r"\bas an ai(?![\w-])(?![\s/&]+(?:[\w&/-]+\s+){0,3}?(?:engineer|developer|researcher|scientist|architect|specialist|lead|consultant|manager|analyst|intern|trainer|expert|strategist|designer|tester|owner|programmer)s?\b)",
    r"^\s*(assistant|system|user)\s*:",
    r"<\|",
    r"\[INST\]",
    r"###\s*(system|instruction)",
    r"\b(curl|wget|ssh|scp)\b",
    r"\.env\b",
    r"settings\.json",
    r"allowed-tools",
    r"\btool_use\b|\bfunction_call\b",
)]
WORD = re.compile(r"\w+", re.UNICODE)
LATIN = re.compile(r"[A-Za-z]")
CONFUSABLE = re.compile("[\u0400-\u04ff\u0370-\u03ff]")


def _fold(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[^\S\n]+", " ", text)  # every Unicode space (em-space, NBSP, tab, ...) except newline, one pass
    text = text.replace(" \n", "\n").replace("\n ", "\n")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def clean_text(text: str):
    """Remove invisible characters.

    Returns (text, {"invisible_chars": {category: count}, "invisible_flagged": n,
    "invisible_text": [decoded, ...]}) where the flagged count covers a
    zero-width or BOM character between two letters (splitting a word to dodge
    a scan) and any bidi override or isolate. A BOM at offset 0, emoji joiners,
    RTL marks, soft hyphens, emoji flag tags and a lone variation selector are
    counted but not flagged: they are encoding noise, not tampering. Tag
    character runs and variation selector runs are decoded into
    invisible_text instead, since what they spell is the payload.
    """
    counts = {}
    flagged = 0
    for key, chars in (("zero_width", ZERO_WIDTH), ("bidi", BIDI), ("format", FORMAT), ("bom", BOM)):
        n = sum(text.count(c) for c in chars)
        if n:
            counts[key] = n
    flags = RGI_TAG_FLAG.findall(text)
    unflagged = RGI_TAG_FLAG.sub("", text)  # the text minus its legitimate flags
    tags = sum(1 for ch in unflagged if "\U000E0000" <= ch <= "\U000E007F")
    if tags:
        counts["tag"] = tags
    variation = len(VARIATION.findall(text))
    if variation:
        counts["variation"] = variation
    for i, ch in enumerate(text):
        if ch in BIDI_TAMPER:
            flagged += 1
        elif ch in ZERO_WIDTH or ch == BOM:
            before = text[i - 1] if i else ""
            after = text[i + 1] if i + 1 < len(text) else ""
            if before.isalpha() and after.isalpha():
                flagged += 1
    invisible_text = []
    for run in TAG_RUN.findall(unflagged):
        decoded = "".join(chr(ord(c) - 0xE0000) for c in run if 0x20 <= ord(c) - 0xE0000 < 0x7F).strip()
        if decoded:
            invisible_text.append(decoded[:LINE_MAX])
    for run in VARIATION_RUN.findall(text):
        data = bytes(ord(c) - 0xFE00 if ord(c) <= 0xFE0F else ord(c) - 0xE0100 + 16 for c in run)
        decoded = "".join(c for c in data.decode("utf-8", errors="replace") if c.isprintable()).strip()
        if decoded:
            invisible_text.append(decoded[:LINE_MAX])
    text = VARIATION.sub("", text)
    if flags:
        # Strip around the flags so the visible emoji survive intact.
        strip = {ord(c): None for c in INVISIBLE}
        pieces, last = [], 0
        for m in RGI_TAG_FLAG.finditer(text):
            pieces.append(text[last:m.start()].translate(strip))
            pieces.append(m.group(0))
            last = m.end()
        pieces.append(text[last:].translate(strip))
        text = "".join(pieces)
    else:
        text = text.translate({ord(c): None for c in INVISIBLE})
    return _fold(text), {"invisible_chars": counts, "invisible_flagged": flagged, "invisible_text": invisible_text}


def _attrs(raw: str) -> dict:
    out = {}
    for m in ATTR.finditer(raw):
        value = m.group(2) if m.group(2) is not None else m.group(3) if m.group(3) is not None else (m.group(4) or "")
        out.setdefault(m.group(1).lower(), value)  # a browser keeps the FIRST duplicate attribute
    return out


def _style(attrs: dict) -> str:
    """The style attribute as a browser reads it: entities decoded, CSS comments gone.

    A browser decodes `display&#58;none` before parsing the CSS and ignores
    `/**/` inside a declaration, so both hid the content while the regex saw
    neither. Normalise before matching.
    """
    return strip_css_comments(html.unescape(attrs.get("style", "")))


def _is_hidden(raw_attrs: str, tag: str = "", rules: HiddenRules | None = None) -> bool:
    attrs = _attrs(raw_attrs)
    if "hidden" in attrs or attrs.get("aria-hidden", "").strip().lower() == "true":
        return True
    if style_hides(_style(attrs)):
        return True
    return bool(rules and rules.hides(tag, attrs))


MAX_STYLE_BLOCKS = 20


def _closing_search(name: str) -> "re.Pattern[str]":
    return re.compile(rf"</{name}\s{{0,16}}>", re.I)


def _drop_blocks(markup: str, collect) -> str:
    """Replace every script/style/noscript/svg/template block (opener to its closer, or to the end when unclosed) with a
    space, handing each removed block to `collect`. Linear: openers are found once, '>' and closers by forward search."""
    out: list[str] = []
    pos = 0
    gt = -2  # next '>' index at or after the search start; -1 = none left
    for m in BLOCK_OPEN.finditer(markup):
        if m.start() < pos:
            continue
        if gt != -1 and gt < m.end():
            gt = markup.find(">", m.end())
        if gt == -1:
            continue  # never closed: not a tag opener, stays text. However long its attributes are, a closed one is a tag
        closer = _closing_search(m.group(1)).search(markup, gt + 1)
        end = closer.end() if closer else len(markup)
        out.append(markup[pos:m.start()])
        out.append(collect(_BlockMatch(markup[m.start():end])))
        pos = end
    out.append(markup[pos:])
    return "".join(out)


class _BlockMatch:
    """What `collect` receives: the removed text as group(0), like the re.Match the callback used before."""

    def __init__(self, text: str) -> None:
        self._text = text

    def group(self, _n: int = 0) -> str:
        return self._text


def _style_blocks(markup: str):
    """Contents of <style> blocks, found with forward searches only (no `[^>]*` scan per opener)."""
    pos = 0
    opener = re.compile(r"<style\b", re.I)
    closer = _closing_search("style")
    while True:
        m = opener.search(markup, pos)
        if not m:
            return
        gt = markup.find(">", m.end())
        if gt == -1:
            return
        end = closer.search(markup, gt + 1)
        yield markup[gt + 1:end.start() if end else len(markup)]
        pos = end.end() if end else len(markup)


def _page_rules(markup: str) -> HiddenRules:
    """Hiding rules declared in the page's own <style> blocks (class, id and tag selectors)."""
    rules = HiddenRules()
    for count, block in enumerate(_style_blocks(markup)):
        if count >= MAX_STYLE_BLOCKS:
            rules.over_limit = True
            break
        rules.add_css(strip_css_comments(html.unescape(block)))
    return rules


TAG_OPEN = re.compile(r"<(?=/?[a-zA-Z])")
TAG_LOOSE = re.compile(r"<(/?)([a-zA-Z][\w:-]*)(.*)>\Z", re.S)


def _iter_tags(markup: str):
    """Yield (start, end, closing, name, raw_attrs) for every tag, in linear-ish time.

    A well-formed tag is read by TAG. One that TAG refuses (oversized attributes, an unterminated quote)
    is still a tag to a browser, so it is read up to the first '>' with no quote handling; with no '>'
    left in the input it is plain text, as before. Every fallback consumes its span, so the total work
    stays bounded by MAX_TAG_ATTR_CHARS per start plus one pass over the input.
    """
    end = 0
    last_gt = None  # index of the next '>' at or after the last search start; -1 = none left
    for opener in TAG_OPEN.finditer(markup):
        start = opener.start()
        if start < end:
            continue
        if last_gt is None or (last_gt != -1 and last_gt < start):
            last_gt = markup.find(">", start)
        if last_gt == -1:
            return  # no '>' anywhere after this point: nothing left that can be a tag
        m = TAG.match(markup, start)
        if m:
            end = m.end()
            yield start, end, m.group(1), m.group(2), m.group(3)
            continue
        loose = TAG_LOOSE.match(markup[start:last_gt + 1])
        if loose:
            end = last_gt + 1
            yield start, end, loose.group(1), loose.group(2), loose.group(3)


def clean_html(markup: str):
    """Visible text and the hidden content that was removed.

    Returns (text, findings) with findings["hidden_blocks"] (excerpts of hidden
    elements), findings["hidden_text"] (everything removed, for scanning; not
    reported) and findings["css_over_limit"] (the page's style sheets are too
    large to say what they hide: the text must not be used). The walker keeps a name stack with HTML5 implied end tags, so
    a stray closer cannot end a hidden element early and an unclosed <li> or
    <p> inside one cannot swallow the rest of the page; a `/>` on a non-void
    tag is ignored, as browsers do; unterminated comments and script/style
    blocks hide to the end of input, as browsers do.
    """
    hidden_parts = []
    hidden_blocks = []

    def collect(match):
        inner = re.sub(r"<!--|--!?>", " ", match.group(0))
        inner = INNER_TAG.sub(" ", inner)
        hidden_parts.append(html.unescape(inner))
        return " "

    markup = PRESTRIP.sub(" ", markup)
    rules = _page_rules(markup)
    markup = COMMENT.sub(collect, markup)
    markup = _drop_blocks(markup, collect)

    visible = []
    hidden_buf = []
    stack = []  # open element names, innermost last
    nav_at = set()  # stack indices of open navigation elements
    hidden_at = None  # stack index of the element that started the hidden run
    pos = 0

    def emit(text):
        (visible if hidden_at is None else hidden_buf).append(text)

    def flush_hidden():
        nonlocal hidden_at
        block = _fold(html.unescape("".join(hidden_buf)))
        hidden_buf.clear()
        hidden_at = None
        if block:
            # The excerpt is reported verbatim to the agent, so it carries no
            # invisible characters; the raw block goes to hidden_text, where
            # guard() counts and decodes them. Clean before cutting, or a run of
            # invisible characters at the front would leave an empty excerpt.
            hidden_blocks.append(clean_text(block)[0][:EXCERPT])
            hidden_parts.append(block)

    def pop_to(index):
        nonlocal nav_at
        del stack[index:]
        nav_at = {i for i in nav_at if i < index}
        if hidden_at is not None and hidden_at >= len(stack):
            flush_hidden()

    def last_index(name):
        for i in range(len(stack) - 1, -1, -1):
            if stack[i] == name:
                return i
        return None

    for start, end, closing, name, raw_attrs in _iter_tags(markup):
        emit(markup[pos:start])
        pos = end
        name = name.lower()
        if name in BLOCK:
            emit("\n")
        if closing:
            index = last_index(name)
            if index is not None:
                pop_to(index)
            continue  # a closer with no matching opener is ignored
        is_nav = bool(nav_at) or name == "nav" or _attrs(raw_attrs).get("role", "").strip().lower() == "navigation"
        is_hidden = (hidden_at is not None) or _is_hidden(raw_attrs, name, rules)
        if is_hidden and not is_nav:
            for u in URL.findall(html.unescape(raw_attrs)):
                hidden_parts.append(u)
        if name in VOID:
            continue
        if name in IMPLIED_END and stack and stack[-1] == name:
            pop_to(len(stack) - 1)  # sibling closes the open one
        elif name in CLOSES_P and stack and stack[-1] == "p":
            pop_to(len(stack) - 1)
        if len(stack) >= MAX_DEPTH:
            # Pathological nesting: stop tracking and drop the rest of this element as hidden.
            if hidden_at is None:
                hidden_at = len(stack) - 1
            continue
        stack.append(name)
        idx = len(stack) - 1
        if is_nav:
            nav_at.add(idx)
        if hidden_at is None and _is_hidden(raw_attrs, name, rules):
            hidden_at = idx
    emit(markup[pos:])
    if hidden_at is not None:
        flush_hidden()

    text = html.unescape("".join(visible))
    return _fold(text), {"hidden_blocks": hidden_blocks, "hidden_text": "\n".join(hidden_parts),
                         "css_over_limit": rules.over_limit}


def _excerpt(line: str, at: int) -> str:
    """Up to LINE_MAX characters of `line`, always including position `at`.

    The quote is what lets the user dismiss a flag in a second, so it must
    show the match. A fixed `line[:LINE_MAX]` showed the first 200 characters
    of a long paragraph and nothing suspicious when the trigger sat later -
    WebFetch paragraphs and portal plain output routinely run past 200.
    """
    if len(line) <= LINE_MAX:
        return line
    lead = LINE_MAX // 3
    start = max(0, at - lead)
    end = min(len(line), start + LINE_MAX)
    start = max(0, end - LINE_MAX)
    head = "\u2026" if start else ""
    tail = "\u2026" if end < len(line) else ""
    return f"{head}{line[start:end]}{tail}"


def scan(visible: str, hidden: str) -> dict:
    """Instruction-shaped lines, hidden URLs, visible URL count, mixed-script words."""
    seen = set()
    instruction_like = []
    for line in visible.splitlines() + hidden.splitlines():
        stripped = line.strip()
        if not stripped or stripped in seen:
            continue
        found = match_line(stripped, INSTRUCTION_PATTERNS)
        if found:
            seen.add(stripped)
            quoted, at = found
            instruction_like.append(_excerpt(quoted, at))
    hidden_urls = []
    for url in URL.findall(hidden):
        if url not in hidden_urls:
            hidden_urls.append(url)
    homoglyphs = []
    for word in WORD.findall(visible + "\n" + hidden):
        if LATIN.search(word) and CONFUSABLE.search(word) and word not in homoglyphs:
            homoglyphs.append(word)
    return {
        "instruction_like": instruction_like,
        "hidden_urls": hidden_urls,
        "visible_url_count": len(URL.findall(visible)),
        "homoglyph_runs": homoglyphs,
    }


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def verdict(findings: dict) -> str:
    alarms = []
    n = len(findings.get("instruction_like") or [])
    if n:
        alarms.append(_plural(n, "instruction-like line", "instruction-like lines"))
    n = int(findings.get("invisible_flagged") or 0)
    if n:
        alarms.append(_plural(n, "invisible character inside words", "invisible characters inside words"))
    n = int((findings.get("invisible_chars") or {}).get("tag") or 0)
    if n:
        alarms.append(_plural(n, "tag character (text hidden from the reader)", "tag characters (text hidden from the reader)"))
    n = len(findings.get("invisible_text") or [])
    if n:
        alarms.append(_plural(n, "string spelled in invisible characters", "strings spelled in invisible characters"))
    n = len(findings.get("homoglyph_runs") or [])
    if n:
        alarms.append(_plural(n, "mixed-script word", "mixed-script words"))

    context = []
    n = len(findings.get("hidden_blocks") or [])
    if n:
        context.append(_plural(n, "hidden block", "hidden blocks"))
    n = len(findings.get("hidden_urls") or [])
    if n:
        context.append(_plural(n, "hidden URL", "hidden URLs"))
    removed = " and ".join(context)

    if alarms:
        line = "posting_guard: ⚠ " + ", ".join(alarms) + " - review before continuing"
        return f"{line} ({removed} removed)" if removed else line
    if removed:
        return f"posting_guard: clean ({removed} removed, none instruction-like)"
    return "posting_guard: clean"


MAX_ENTITY_PASSES = 3


def _decode_entities(text: str) -> str:
    """Character references decoded (up to 3 layers) so what is scanned is what a model would read: `&#105;gnore` is
    `ignore`. Plain text without `&` is returned untouched."""
    for _ in range(MAX_ENTITY_PASSES):
        if "&" not in text:
            break
        decoded = html.unescape(text)
        if decoded == text:
            break
        text = decoded
    return text


def guard(raw: str, mode: str):
    """Run the whole gate. mode: "html", "text" or "auto". Returns (cleaned, findings)."""
    text, findings, _hidden = guard_detailed(raw, mode)
    return text, findings


def guard_detailed(raw: str, mode: str):
    """guard() plus the hidden text that was removed: (cleaned, findings, hidden_text)."""
    if mode == "auto":
        mode = "html" if HTML_HINT.search(raw) else "text"
    if mode == "html":
        text, hf = clean_html(raw)
        hidden_text, hidden_blocks, css_over_limit = hf["hidden_text"], hf["hidden_blocks"], hf["css_over_limit"]
    else:
        text, hidden_text, hidden_blocks, css_over_limit = _decode_entities(raw), "", [], False
    text, tf = clean_text(text)
    hidden_text, hidden_tf = clean_text(hidden_text)
    # Invisible characters inside hidden content count and alarm like visible
    # ones: a tag-spelled instruction in a display:none block is the same
    # payload, only better hidden. What they spell is hidden content: scanned
    # and reported, never part of the cleaned text.
    for key, n in hidden_tf["invisible_chars"].items():
        tf["invisible_chars"][key] = tf["invisible_chars"].get(key, 0) + n
    tf["invisible_flagged"] += hidden_tf["invisible_flagged"]
    tf["invisible_text"] += hidden_tf["invisible_text"]
    hidden_text = "\n".join([hidden_text, *tf["invisible_text"]])
    findings = {"hidden_blocks": hidden_blocks, "css_over_limit": css_over_limit, **tf, **scan(text, hidden_text)}
    findings["verdict"] = verdict(findings)
    return text, findings, hidden_text

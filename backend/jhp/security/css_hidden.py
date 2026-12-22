"""Does this CSS hide text from a person while leaving it in the document a model reads?

Derived from ai-job-search (c) Mads Lorentzen, MIT (the HIDDEN_STYLE rules of tools/posting_guard.py at d554e79),
rewritten as a declaration parser with numeric thresholds. The style is read the way a browser reads it: entities
and CSS comments are gone before this runs, CSS escapes (`d\\69splay:none`) are decoded here, the LAST declaration
of a property wins, and custom properties (`--x`) never count.

Hidden: display:none, visibility:hidden|collapse, opacity <= 5%, font-size <= 1px, transparent or fully
transparent-alpha text colour, white text on an explicitly white background, clip/clip-path that clips everything,
transform scale(0), content shoved far off screen, and a box collapsed to <= 1px whose overflow is clipped.
"""
from __future__ import annotations

import re

_ESCAPE = re.compile(r"\\([0-9a-fA-F]{1,6})\s?|\\(.)", re.S)
_LENGTH = re.compile(r"^([+-]?(?:\d+\.?\d*|\.\d+))\s*([a-z%]*)$")
_RGBA_ZERO_ALPHA = re.compile(r"^(?:rgba|hsla)\(.*(?:,|/)\s*(?:0|0?\.0+|0%)\s*\)$")

OPACITY_MAX = 0.1
FONT_PX_MAX = 3.5  # 3px, 0.2rem
OFFSCREEN_PX = -900.0
FAR_PX = 5000.0  # |offset| beyond this is off screen in either direction
SCALE_MAX = 0.01
NEAR_WHITE = 245
COLLAPSED_PX = 1.0
_PX_PER = {"px": 1.0, "pt": 1.33, "pc": 16.0, "em": 16.0, "rem": 16.0, "ex": 8.0, "ch": 8.0, "vw": 10.0, "vh": 10.0,
           "cm": 37.8, "mm": 3.78, "in": 96.0, "": 1.0}


def strip_css_comments(text: str) -> str:
    """Remove /* ... */ in linear time; an unterminated comment runs to the end, as in a browser."""
    out: list[str] = []
    pos = 0
    while True:
        start = text.find("/*", pos)
        if start == -1:
            out.append(text[pos:])
            return "".join(out)
        out.append(text[pos:start])
        end = text.find("*/", start + 2)
        if end == -1:
            return "".join(out)
        pos = end + 2


def unescape_css(text: str) -> str:
    def repl(m: re.Match[str]) -> str:
        if m.group(1) is not None:
            code = int(m.group(1), 16)
            return chr(code) if 0 < code <= 0x10FFFF else ""
        return m.group(2)

    return _ESCAPE.sub(repl, text)


MAX_STYLE_CHARS = 4000  # one inline style or one rule body; longer text is cut before any regex sees it
MAX_VALUE_CHARS = 300  # one declaration value (a hiding value is a few characters)


def _strip_important(value: str) -> str:
    value = value.strip()
    if value.endswith("important"):
        head = value[: -len("important")].rstrip()
        if head.endswith("!"):
            return head[:-1].rstrip()
    return value


def _declarations(style: str) -> dict[str, str]:
    decls: dict[str, str] = {}
    for part in unescape_css(style[:MAX_STYLE_CHARS]).split(";"):
        name, sep, value = part.partition(":")
        name = name.strip().lower()
        if not sep or not name or name.startswith("--"):
            continue
        decls[name] = _strip_important(value.lower()[:MAX_VALUE_CHARS])  # the last declaration wins
    return decls


def _px(value: str) -> float | None:
    """A length in approximate pixels; percentages are returned as-is by _pct."""
    m = _LENGTH.match(value.replace(" ", ""))
    if not m or m.group(2) == "%":
        return None
    factor = _PX_PER.get(m.group(2))
    return float(m.group(1)) * factor if factor is not None else None


def _pct(value: str) -> float | None:
    m = _LENGTH.match(value.replace(" ", ""))
    return float(m.group(1)) if m and m.group(2) == "%" else None


_HEX = re.compile(r"^#([0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$")
_RGB = re.compile(r"^rgba?\((\d+)[,\s]+(\d+)[,\s]+(\d+)")


def _rgb(value: str) -> tuple[int, int, int] | None:
    v = _compact(value)
    if v == "white":
        return (255, 255, 255)
    m = _HEX.match(v)
    if m:
        h = m.group(1)
        h = "".join(c * 2 for c in h) if len(h) == 3 else h
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    m = _RGB.match(v)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def _near_white(value: str) -> bool:
    rgb = _rgb(value)
    return rgb is not None and min(rgb) >= NEAR_WHITE


_SCALE_ARGS = re.compile(r"scale(?:x|y|z|3d)?\(([^)]*)\)")
_TRANSLATE_ARGS = re.compile(r"translate(?:x|y|3d)?\(([^)]*)\)")


def _numbers(args: str) -> list[float]:
    out: list[float] = []
    for part in re.split(r"[,\s]+", args.strip()):
        try:
            out.append(float(part))
        except ValueError:
            continue
    return out


def _transform_hides(value: str) -> bool:
    compact = value.lower()
    for args in _SCALE_ARGS.findall(compact):
        nums = _numbers(args)
        if nums and max(abs(n) for n in nums) <= SCALE_MAX:
            return True
    for args in _TRANSLATE_ARGS.findall(compact):
        for part in re.split(r"[,\s]+", args.strip()):
            px = _px(part)
            if px is not None and abs(px) >= FAR_PX:
                return True
    return False


def _degenerate_clip_path(value: str) -> bool:
    v = _compact(value)
    if v.startswith(("inset(100%", "inset(50%", "circle(0", "ellipse(0")):
        return True
    m = re.match(r"^polygon\((.*)\)$", v)
    if not m:
        return False
    points = [pt for pt in re.split(r",", re.sub(r"^(?:nonzero|evenodd),", "", m.group(1))) if pt]
    return bool(points) and len(set(points)) == 1


def _compact(value: str) -> str:
    return re.sub(r"\s+", "", value)


def _transparent(value: str) -> bool:
    v = _compact(value)
    return v == "transparent" or bool(_RGBA_ZERO_ALPHA.match(v))


def _collapsed(decls: dict[str, str]) -> bool:
    small = False
    for prop in ("height", "max-height", "width", "max-width"):
        if prop in decls:
            px = _px(decls[prop])
            pct = _pct(decls[prop])
            if (px is not None and px <= COLLAPSED_PX) or (pct is not None and pct <= 0):
                small = True
    clipped = any(decls.get(p, "") in ("hidden", "clip") for p in ("overflow", "overflow-x", "overflow-y"))
    return small and clipped


def _filter_hides(value: str) -> bool:
    m = re.search(r"opacity\(\s*([^)]*)\)", value.lower())
    if not m:
        return False
    raw = m.group(1).strip()
    pct = _pct(raw)
    try:
        opacity = pct / 100 if pct is not None else float(raw)
    except ValueError:
        return False
    return opacity <= OPACITY_MAX


def style_hides(style: str) -> bool:
    d = _declarations(style)
    if d.get("display") == "none" or d.get("visibility") in ("hidden", "collapse"):
        return True
    if "opacity" in d:
        raw = d["opacity"]
        pct = _pct(raw)
        try:
            opacity = pct / 100 if pct is not None else float(raw)
        except ValueError:
            opacity = None
        if opacity is not None and opacity <= OPACITY_MAX:
            return True
    if "font-size" in d:
        px = _px(d["font-size"])
        if px is not None and px <= FONT_PX_MAX:
            return True
    color = _compact(d.get("color", ""))
    if color and _transparent(color):
        return True
    background = _compact(d.get("background-color", d.get("background", "")))
    if color and background and (color == background or (_near_white(color) and _near_white(background))):
        return True  # same colour on the same colour, or white-ish on white-ish
    if _compact(d.get("clip", "")).startswith("rect(0") or ("clip-path" in d and _degenerate_clip_path(d["clip-path"])):
        return True
    if _transform_hides(d.get("transform", "")) or d.get("scale", "").strip() in ("0", "0 0"):
        return True
    if d.get("content-visibility") == "hidden" or _filter_hides(d.get("filter", "")):
        return True
    for prop in ("left", "top", "right", "bottom", "margin-left", "margin-top", "text-indent"):
        if prop in d:
            px, pct = _px(d[prop]), _pct(d[prop])
            if (px is not None and px <= OFFSCREEN_PX) or (pct is not None and pct <= OFFSCREEN_PX):
                return True
            if prop in ("left", "top", "right", "bottom") and px is not None and px >= FAR_PX:
                return True
    clipped = any(d.get(p, "") in ("hidden", "clip") for p in ("overflow", "overflow-x", "overflow-y"))
    if clipped and "text-indent" in d and (_pct(d["text-indent"]) or 0) >= 100:
        return True
    return _collapsed(d)


# ---------------------------------------------------------------------------- <style> blocks

_SIMPLE_SELECTOR = re.compile(r"^(?:(?P<tag>[a-z][a-z0-9-]*)|\.(?P<cls>[\w-]+)|#(?P<id>[\w-]+))$", re.I)
MAX_RULES = 500
MAX_CSS_CHARS = 256 * 1024  # total <style> text read per posting
MAX_SELECTOR_CHARS = 200
MAX_SELECTORS_PER_RULE = 20


class HiddenRules:
    """Selectors of <style> blocks whose declarations hide content. Parsed in linear time: the text is split on `}`
    and each piece partitioned at its last `{`, so brace-free runs, unbalanced braces and deep nesting cost O(n).
    Targets are simple selectors (tag, .class, #id, comma lists); for a compound selector (`span.x`, `div .x`,
    `a > .x:hover`, `[data-h]`) every class and id of its LAST compound is taken, which over-hides rather than
    misses."""

    def __init__(self) -> None:
        self.tags: set[str] = set()
        self.classes: set[str] = set()
        self.ids: set[str] = set()
        self.attrs: set[str] = set()
        self._budget = MAX_CSS_CHARS
        self._rules = 0

    def add_css(self, css: str) -> None:
        css = css[: self._budget]
        self._budget -= len(css)
        for piece in css.split("}"):
            head, brace, body = piece.rpartition("{")
            if not brace or self._rules >= MAX_RULES:
                continue
            self._rules += 1
            if not style_hides(body[:4000]):
                continue
            selectors = head.rsplit("{", 1)[-1].split(",")
            for selector in selectors[:MAX_SELECTORS_PER_RULE]:
                self._add_selector(selector.strip()[-MAX_SELECTOR_CHARS:])

    def _add_selector(self, selector: str) -> None:
        simple = _SIMPLE_SELECTOR.match(selector)
        if simple:
            if simple.group("tag"):
                self.tags.add(simple.group("tag").lower())
            elif simple.group("cls"):
                self.classes.add(simple.group("cls"))
            else:
                self.ids.add(simple.group("id"))
            return
        last = re.split(r"[\s>+~]+", selector)[-1] if selector else ""
        self.classes.update(re.findall(r"\.([\w-]+)", last))
        self.ids.update(re.findall(r"#([\w-]+)", last))
        self.attrs.update(a.lower() for a in re.findall(r"\[\s*([\w-]+)", last))

    def hides(self, tag: str, attrs: dict[str, str]) -> bool:
        if tag in self.tags or attrs.get("id", "") in self.ids or any(a in self.attrs for a in attrs):
            return True
        return any(c in self.classes for c in attrs.get("class", "").split())

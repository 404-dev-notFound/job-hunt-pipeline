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
_WHITE = frozenset({"white", "#fff", "#ffffff", "#fffffff", "rgb(255,255,255)", "rgb(255 255 255)", "rgba(255,255,255,1)"})
_RGBA_ZERO_ALPHA = re.compile(r"^(?:rgba|hsla)\(.*(?:,|/)\s*(?:0|0?\.0+|0%)\s*\)$")
_SCALE_ZERO = re.compile(r"scale(?:x|y|3d)?\(\s*0(?:\.0+)?\s*(?:,\s*0(?:\.0+)?\s*)*(?:,\s*[\d.]+\s*)?\)")

OPACITY_MAX = 0.05
FONT_PX_MAX = 1.0
OFFSCREEN_PX = -900.0
COLLAPSED_PX = 1.0
_PX_PER = {"px": 1.0, "pt": 1.33, "pc": 16.0, "em": 16.0, "rem": 16.0, "ex": 8.0, "ch": 8.0, "vw": 10.0, "vh": 10.0,
           "cm": 37.8, "mm": 3.78, "in": 96.0, "": 1.0}


def unescape_css(text: str) -> str:
    def repl(m: re.Match[str]) -> str:
        if m.group(1) is not None:
            code = int(m.group(1), 16)
            return chr(code) if 0 < code <= 0x10FFFF else ""
        return m.group(2)

    return _ESCAPE.sub(repl, text)


def _declarations(style: str) -> dict[str, str]:
    decls: dict[str, str] = {}
    for part in unescape_css(style).split(";"):
        name, sep, value = part.partition(":")
        name = name.strip().lower()
        if not sep or not name or name.startswith("--"):
            continue
        decls[name] = re.sub(r"\s*!important\s*$", "", value.strip().lower())  # the last declaration wins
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
    if color in _WHITE and background in _WHITE:
        return True
    clip = _compact(d.get("clip", ""))
    if clip.startswith("rect(0") or "clip-path" in d and _compact(d["clip-path"]).startswith("inset(100%"):
        return True
    if any(_SCALE_ZERO.search(d.get(p, "")) for p in ("transform", "scale")) or d.get("scale", "") in ("0", "0 0"):
        return True
    for prop in ("left", "top", "right", "bottom", "margin-left", "margin-top", "text-indent"):
        if prop in d:
            px, pct = _px(d[prop]), _pct(d[prop])
            if (px is not None and px <= OFFSCREEN_PX) or (pct is not None and pct <= OFFSCREEN_PX):
                return True
    return _collapsed(d)


# ---------------------------------------------------------------------------- <style> blocks

_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_SIMPLE_SELECTOR = re.compile(r"^(?:(?P<tag>[a-z][a-z0-9-]*)|\.(?P<cls>[\w-]+)|#(?P<id>[\w-]+))$", re.I)
MAX_RULES = 500


class HiddenRules:
    """Selectors (tag, .class, #id, comma lists) of <style> blocks whose declarations hide content."""

    def __init__(self) -> None:
        self.tags: set[str] = set()
        self.classes: set[str] = set()
        self.ids: set[str] = set()

    def add_css(self, css: str) -> None:
        for count, m in enumerate(_RULE.finditer(css)):
            if count >= MAX_RULES:
                break
            if not style_hides(m.group(2)):
                continue
            for selector in m.group(1).split(","):
                simple = _SIMPLE_SELECTOR.match(selector.strip())
                if not simple:
                    continue
                if simple.group("tag"):
                    self.tags.add(simple.group("tag").lower())
                elif simple.group("cls"):
                    self.classes.add(simple.group("cls"))
                else:
                    self.ids.add(simple.group("id"))

    def hides(self, tag: str, attrs: dict[str, str]) -> bool:
        if tag in self.tags or attrs.get("id", "") in self.ids:
            return True
        return any(c in self.classes for c in attrs.get("class", "").split())

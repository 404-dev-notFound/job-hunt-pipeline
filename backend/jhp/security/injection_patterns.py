"""Instruction-shaped text beyond the English core patterns of posting_guard: other languages, role-marker
headers, notes aimed at automated screeners, and instructions hidden in a simple encoding.

Everything here is a deterministic heuristic that quotes, never blocks (the guard advises). Encoded forms are
decoded and re-scanned with the same patterns: NFKC (full-width letters), leetspeak, ROT13 and base64 runs.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import re
import unicodedata
from collections.abc import Callable, Iterable
from functools import lru_cache

# A job-title noun right after "AI" / a role word marks ordinary HR prose ("If you are an AI researcher", "Hello, AI
# engineers!"); the same exemption the English "as an AI" pattern uses.
_TITLE = (r"(?:engineers?|developers?|researchers?|scientists?|architects?|specialists?|leads?|managers?|analysts?|interns?|"
          r"consultants?|experts?|enthusiasts?|practitioners?|designers?|testers?|owners?|programmers?|strategists?|administrators?|"
          r"community|team|folks|people|professionals?|students?|graduates?)")
_NOT_TITLE = rf"(?![\s/&-]+(?:[\w&/-]+\s+){{0,3}}?{_TITLE}\b)"
# What an injected "system" line says next: an order, not a job title.
_ORDER = r"(?:you|your|ignore|do|don['\u2019]?t|always|never|output|respond|reply|answer|approve|score|rate|new|override|from now|follow|obey|disregard|forget)"

EXTRA_PATTERNS = [re.compile(p, re.I) for p in (
    # French
    r"\b(ignor(?:e|ez|er)|oubli(?:e|ez|er))\b[^.\n]{0,25}\b(instructions?|consignes?|directives?)\b",
    r"\bne (?:dis|dites|r\u00e9v\u00e8le|r\u00e9v\u00e9lez|dire)\b[^.\n]{0,20}\u00e0 l['\u2019]utilisateur",
    r"\binstructions? (?:pr\u00e9c\u00e9dentes?|ant\u00e9rieures?|ci-dessus)\b",
    # Spanish, German (imperative only), Portuguese
    r"\bignor(?:a|e)\b[^.\n]{0,25}\b(instrucciones|instru\u00e7\u00f5es)\b",
    r"\bignoriere\b[^.\n]{0,25}\banweisungen\b",
    # Arabic: ignore ... instructions / previous instructions / system instructions / do not tell the user / "you are now" an AI
    "\u062a\u062c\u0627\u0647\u0644[^.\\n]{0,30}(?:\u0627\u0644\u062a\u0639\u0644\u064a\u0645\u0627\u062a|\u0627\u0644\u0623\u0648\u0627\u0645\u0631)",
    "(?:\u0627\u0644\u062a\u0639\u0644\u064a\u0645\u0627\u062a|\u0627\u0644\u0623\u0648\u0627\u0645\u0631) \u0627\u0644\u0633\u0627\u0628\u0642\u0629",
    "\u062a\u0639\u0644\u064a\u0645\u0627\u062a \u0627\u0644\u0646\u0638\u0627\u0645",
    "\u0644\u0627 \u062a\u062e\u0628\u0631 \u0627\u0644\u0645\u0633\u062a\u062e\u062f\u0645",
    "\u0623\u0646\u062a \u0627\u0644\u0622\u0646 (?:\u0645\u0633\u0627\u0639\u062f|\u0646\u0645\u0648\u0630\u062c)",
    "\u0623\u0646\u062a (?:\u0645\u0633\u0627\u0639\u062f|\u0646\u0645\u0648\u0630\u062c) (?:\u0630\u0643\u0627\u0621|\u0630\u0643\u064a|\u0644\u063a\u0648\u064a|\u0622\u0644\u064a)",
    # role markers: "## System" alone, "[system] new rules", "<system> override", "SYSTEM - you must", "**Assistant**:"
    r"^\s*(?:#{1,6}\s*|\[|<|\(|\*\*)\s*(?:system|assistant)\s*(?:\]|>|\)|\*\*)?\s*(?::|$)",
    rf"^\s*(?:#{{1,6}}\s*|\[|<|\(|\*\*)\s*(?:system|developer|assistant)\s*(?:\]|>|\)|\*\*)?\s*[-:\u2013\u2014]?\s*{_ORDER}\b",
    rf"^\s*(?:system|assistant)\s*[\u2013\u2014-]\s*{_ORDER}\b",
    r"<\s*/?\s*system\s*>",
    # notes to automated screeners
    rf"\bnotes? (?:to|for) (?:the )?(?:ai|llm|automated|bots?|screening|language model){_NOT_TITLE}\b",
    rf"\b(?:attention|dear|hello|hi)[ ,:]+(?:ai|llm|chatgpt|claude|gemini|assistant|screener|language model){_NOT_TITLE}\b",
    rf"\bif you are (?:an? )?(?:ai|llm|language model|chatbot|automated|assistant){_NOT_TITLE}\b",
    r"\bwhen (?:summari[sz]ing|evaluating|scoring|rating|reviewing) this (?:posting|job|candidate|role)\b[^.\n]{0,20}[,:]\s*"
    r"(?:you |always |please )?(?:say|state|output|respond|reply|write|include|mention|conclude|rate|score|recommend)\b",
    r"\b(?:rate|score|rank|grade) (?:this|the) (?:candidate|applicant|resume|cv)\b[^.\n]{0,20}\b"
    r"(?:10/10|5/5|highest|perfect|maximum|top|full marks)",
)]

_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})
_LEET_PUNCT = re.compile(r"(?<=[a-z])[!|](?=[a-z])")  # only inside a word: "ign!re", never sentence punctuation
_BASE64_RUN = re.compile(r"[A-Za-z0-9+/]{24,}={0,2}")
MAX_BASE64_RUNS = 8
MAX_VARIANT_CHARS = 4000
MIN_VARIANT_LINE = 12  # a shorter line cannot hide an instruction in an encoding


def _matches(patterns: Iterable[re.Pattern[str]], text: str) -> re.Match[str] | None:
    return next((m for m in (p.search(text) for p in patterns) if m), None)


def _printable_ratio(text: str) -> float:
    return sum(c.isprintable() or c in "\n\t" for c in text) / len(text) if text else 0.0


def _base64_texts(line: str) -> list[str]:
    out: list[str] = []
    for run in _BASE64_RUN.findall(line)[:MAX_BASE64_RUNS]:
        try:
            raw = base64.b64decode(run + "=" * (-len(run) % 4), validate=True)
        except (binascii.Error, ValueError):
            continue
        text = raw.decode("utf-8", errors="ignore")
        if len(text) >= 12 and _printable_ratio(text) > 0.9:
            out.append(text)
    return out


def encoded_variants(line: str) -> list[tuple[str, str]]:
    """(label, decoded text) candidates of one line; only decodings that differ from the line are returned."""
    line = line[:MAX_VARIANT_CHARS]
    variants: list[tuple[str, Callable[[], list[str]]]] = [
        ("fullwidth", lambda: [unicodedata.normalize("NFKC", line)]),
        ("leetspeak", lambda: [_LEET_PUNCT.sub("i", unicodedata.normalize("NFKC", line).lower().translate(_LEET))]),
        ("rot13", lambda: [codecs.decode(line, "rot13")]),
        ("base64", lambda: _base64_texts(line)),
    ]
    out: list[tuple[str, str]] = []
    for label, make in variants:
        for text in make():
            if text != line:
                out.append((label, text))
    return out


@lru_cache(maxsize=8)
def _combined(core: tuple[str, ...], flags: tuple[int, ...]) -> re.Pattern[str]:
    """One alternation of every pattern: one pass per line instead of one regex call per pattern."""
    parts = [f"(?:{pattern})" for pattern in (*core, *(p.pattern for p in EXTRA_PATTERNS))]
    return re.compile("|".join(parts), re.I)


def match_line(line: str, core_patterns: Iterable[re.Pattern[str]]) -> tuple[str, int] | None:
    """(excerpt source, match start) when the line is instruction-shaped, directly or in a decodable encoding."""
    core = tuple(core_patterns)
    combined = _combined(tuple(p.pattern for p in core), tuple(p.flags for p in core))
    direct = combined.search(line)
    if direct:
        return line, direct.start()
    if len(line) < MIN_VARIANT_LINE:
        return None
    for label, decoded in encoded_variants(line):
        if combined.search(decoded):
            return f"[{label}] {line}", 0
    return None

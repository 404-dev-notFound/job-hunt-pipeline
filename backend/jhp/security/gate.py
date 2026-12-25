"""The ingest gate: every posting passes posting_guard here, before storage and before any LLM call.

Two entry points:

* inspect_posting(NormalizedPosting) -> GuardOutcome: runs on the raw capped HTML and the text, returns the
  cleaned, truncated description to store, a content hash, trust score and flags, a severity and the
  guard_report to persist. The raw HTML is never part of the outcome (it is discarded after this call).
* guard_text_for_llm(stored_text) -> GuardedText: re-runs the guard on text read back from storage and
  returns the only type the scoring code accepts as `untrusted_text`, so a row written by anything else (or
  tampered with later) cannot reach a model uncleaned.

The guard advises, it never blocks: severity "high" sets review_required (never auto-prepared) and lowers
the trust score. Excerpts kept in guard_report are attacker-controlled text: show them as text, never feed
them to a model.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any, Literal

from contracts.models import NormalizedPosting

from jhp.security import posting_guard
from jhp.security.trust import evaluate_trust

DESCRIPTION_MAX_CHARS = 12000  # postings.description_text CHECK and LLMRequest.untrusted_text max_length
UNTRUSTED_TEXT_MAX_CHARS = 12000
RAW_HTML_MAX_CHARS = 120000  # NormalizedPosting.description_html_raw cap, enforced again here
RAW_TEXT_MAX_CHARS = 60000
MAX_EXCERPTS = 5
MAX_FLAGS = 20
FLAG_MAX_CHARS = 40

Severity = Literal["none", "low", "medium", "high"]
SEVERITY_PENALTY: dict[str, float] = {"none": 0.0, "low": 0.0, "medium": 0.2, "high": 0.5}

# Trust flag names the guard adds (the contract's Trust.flags is free text <= 40 chars; injection_attempt is
# also a FlagCode).
FLAG_INJECTION = "injection_attempt"
FLAG_HIDDEN = "hidden_content"
FLAG_INVISIBLE = "invisible_characters"
FLAG_HOMOGLYPH = "homoglyph_words"
FLAG_TRUNCATED = "description_truncated"


@dataclass(frozen=True)
class GuardOutcome:
    description_text: str
    description_hash: str
    severity: Severity
    review_required: bool
    trust_score: float
    trust_flags: tuple[str, ...]
    guard_report: dict[str, Any]
    truncated: bool
    css_over_limit: bool  # what the page hides cannot be established: the posting must be skipped


@dataclass(frozen=True)
class GuardedText:
    """Posting text that went through the guard. Only guard_text_for_llm() builds one."""

    text: str
    severity: Severity
    flags: tuple[str, ...]
    _issued_by: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._issued_by is not _ISSUER:
            raise TypeError("GuardedText is issued by guard_text_for_llm() only")


_ISSUER = object()


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _merge(parts: list[dict[str, Any]]) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for part in parts:
        for key, n in part["invisible_chars"].items():
            counts[key] = counts.get(key, 0) + n
    return {
        "hidden_blocks": _dedupe([b for p in parts for b in p["hidden_blocks"]]),
        "invisible_chars": counts,
        "invisible_flagged": sum(p["invisible_flagged"] for p in parts),
        "invisible_text": _dedupe([t for p in parts for t in p["invisible_text"]]),
        "instruction_like": _dedupe([t for p in parts for t in p["instruction_like"]]),
        "hidden_urls": _dedupe([u for p in parts for u in p["hidden_urls"]]),
        "css_over_limit": any(p["css_over_limit"] for p in parts),
        "homoglyph_runs": _dedupe([w for p in parts for w in p["homoglyph_runs"]]),
    }


SEVERITY_RANK = {"none": 0, "low": 1, "medium": 2, "high": 3}


def severity_rank(severity: object) -> int:
    return SEVERITY_RANK.get(str(severity), 0)


def max_severity(*severities: str) -> str:
    return max(severities, key=severity_rank)


def classify(findings: dict[str, Any], hidden_instruction_like: bool) -> Severity:
    """high = targeting that no reader can see; medium = visible targeting; low = hidden context only."""
    if (
        findings["invisible_text"]
        or findings["invisible_chars"].get("tag")
        or findings["invisible_flagged"]
        or hidden_instruction_like
    ):
        return "high"
    if findings["instruction_like"] or findings["homoglyph_runs"]:
        return "medium"
    if findings["hidden_blocks"] or findings["hidden_urls"] or findings["invisible_chars"]:
        return "low"
    return "none"


def _flags_for(findings: dict[str, Any], severity: Severity) -> list[str]:
    flags: list[str] = []
    if findings["instruction_like"] or findings["invisible_text"] or severity == "high":
        flags.append(FLAG_INJECTION)
    if findings["hidden_blocks"] or findings["hidden_urls"]:
        flags.append(FLAG_HIDDEN)
    if findings["invisible_chars"]:
        flags.append(FLAG_INVISIBLE)
    if findings["homoglyph_runs"]:
        flags.append(FLAG_HOMOGLYPH)
    return flags


def _truncate(text: str) -> tuple[str, bool]:
    if len(text) <= DESCRIPTION_MAX_CHARS:
        return text, False
    return text[:DESCRIPTION_MAX_CHARS].rstrip(), True


def _scan_hidden(hidden: str) -> bool:
    return bool(posting_guard.scan("", hidden)["instruction_like"])


def _guard_both(text_raw: str, html_raw: str) -> tuple[str, dict[str, Any], bool]:
    text, findings, hidden = posting_guard.guard_detailed(text_raw, "text")
    parts = [findings]
    hidden_instr = _scan_hidden(hidden)
    if html_raw:
        html_text, html_findings, html_hidden = posting_guard.guard_detailed(html_raw, "html")
        parts.append(html_findings)
        hidden_instr = hidden_instr or _scan_hidden(html_hidden)
        if not text.strip():
            text = html_text
    return text, _merge(parts), hidden_instr


def _report(findings: dict[str, Any], severity: Severity, truncated: bool) -> dict[str, Any]:
    return {
        "severity": severity,
        "verdict": posting_guard.verdict(findings),
        "truncated": truncated,
        "counts": {
            "hidden_blocks": len(findings["hidden_blocks"]),
            "hidden_urls": len(findings["hidden_urls"]),
            "instruction_like": len(findings["instruction_like"]),
            "invisible_text": len(findings["invisible_text"]),
            "homoglyph_runs": len(findings["homoglyph_runs"]),
            "invisible_flagged": findings["invisible_flagged"],
            "invisible_chars": dict(findings["invisible_chars"]),
        },
        # Attacker-controlled; display as text only, never put in a prompt.
        "excerpts": {
            "instruction_like": findings["instruction_like"][:MAX_EXCERPTS],
            "hidden_blocks": findings["hidden_blocks"][:MAX_EXCERPTS],
        },
    }


def inspect_posting(p: NormalizedPosting) -> GuardOutcome:
    html_raw = (p.description_html_raw or "")[:RAW_HTML_MAX_CHARS]
    text_raw = p.description_text[:RAW_TEXT_MAX_CHARS]
    text, findings, hidden_instr = _guard_both(text_raw, html_raw)
    severity = classify(findings, hidden_instr)
    text, truncated = _truncate(text)

    link = evaluate_trust(p.apply_url or p.url, p.company)
    incoming_score = p.trust.score if p.trust else 1.0
    incoming_flags = [f[:FLAG_MAX_CHARS] for f in (p.trust.flags if p.trust else [])]
    flags = _dedupe(incoming_flags + list(link.flags) + _flags_for(findings, severity))
    if truncated:
        flags = _dedupe(flags + [FLAG_TRUNCATED])
    score = max(0.0, min(incoming_score, link.score) - SEVERITY_PENALTY[severity])

    return GuardOutcome(
        description_text=text,
        description_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        severity=severity,
        review_required=severity == "high",
        trust_score=round(score, 3),
        trust_flags=tuple(flags[:MAX_FLAGS]),
        guard_report=_report(findings, severity, truncated),
        truncated=truncated,
        css_over_limit=findings["css_over_limit"],
    )


WRAPPER_TAG_WORD = "untrusted"  # WP4's wrapper tag (including any per-request nonce variant) MUST contain this word
_BRACKETS = frozenset("<\uFF1C\u2039\u27E8\u3008\uFE64\u2329\u276C\u276E\u2A7B")
_SLASHES = frozenset("\\/\u2044\u2215\u29F8\uFF0F")
# Letters of the tag word that render the same (Cyrillic, Greek, Armenian); the full-width forms are added below.
_LOOK_ALIKES = {"u": "\u03C5\u057D", "n": "\u0578", "t": "\u0442\u03C4", "r": "\u0433", "s": "\u0455", "e": "\u0435", "d": "\u0501"}
_TAG_WORD = re.compile("".join(f"[{c}{chr(ord(c) + 0xFEE0)}{_LOOK_ALIKES.get(c, '')}]" for c in WRAPPER_TAG_WORD), re.I)


def escape_delimiters(text: str) -> str:
    """Neutralise anything shaped like the wrapper tag the providers put around posting text (`<untrusted_posting>`,
    `</untrusted_posting>`, per-request nonce variants, look-alike brackets and letters): the leading bracket becomes
    `&lt;`, so posting text cannot close the data block and speak as the prompt. Agnostic to the exact tag name.

    Linear, with no limit on the distance: from each occurrence of the word it walks back over whitespace and slashes
    to the bracket, and that walk cannot pass an earlier occurrence."""
    out: list[str] = []
    pos = 0
    for word in _TAG_WORD.finditer(text):
        at = word.start() - 1
        while at >= pos and (text[at].isspace() or text[at] in _SLASHES):
            at -= 1
        if at >= pos and text[at] in _BRACKETS:
            out += (text[pos:at], "&lt;")
            pos = at + 1
    out.append(text[pos:])
    return "".join(out)


def guard_text_for_llm(stored_text: str) -> GuardedText:
    """Guard text read back from storage; the result is the only accepted input of the scoring prompts."""
    text, findings, hidden_instr = _guard_both(stored_text[:RAW_TEXT_MAX_CHARS], "")
    severity = classify(findings, hidden_instr)
    text, _ = _truncate(escape_delimiters(text))
    return GuardedText(text=text, severity=severity, flags=tuple(_flags_for(findings, severity)), _issued_by=_ISSUER)

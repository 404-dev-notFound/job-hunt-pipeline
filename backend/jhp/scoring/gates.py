"""Veto gates, decided in code. The model reads the posting and reports what it found; this module decides what
that means. A gate FAIL changes the verdict to Skip (gate) and never the number.

Derived from ai-job-search (c) Mads Lorentzen, MIT (04-job-evaluation.md at d554e79: Eligibility Gate, Language
Gate, Location pass/fail) and the verdict-veto rules of rank_state.py:

* A FAIL is only believed with a quote that really occurs in the posting; an unverifiable FAIL becomes FLAG
  (a hostile or hallucinating model cannot skip a job on an invented sentence).
* Silence is neither permission nor refusal. For a candidate who needs a permit, a work-authorisation PASS with no
  verifying quote becomes FLAG, so the user sees that it is open; that flag never holds a job back. Eligibility stays
  PASS: most postings say nothing about permits, and saying nothing is not a restriction.
* An explicit refusal or citizens-only rule in the posting (permits.find_permit_refusal) flags eligibility with that
  sentence as the quote, whatever the model answered. `held` lists the flags that stop automatic preparation: an
  eligibility flag counts only with a quote that occurs in the posting.
* A language the posting requires that the profile does not declare is a FAIL when the posting really names it.
* The location gate is the deterministic location filter's decision when the filter rejects the posting.
* The sponsorship keywords decide work_auth deterministically for a candidate who needs sponsorship.
* `experience` (years, leadership) and `education` (degree) are decided by code alone (requirements.py): a FAIL is a
  requirement the posting states and the confirmed facts miss by a wide margin. Their FLAG is information, not a hold.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from contracts.models import Evaluation, Profile

from jhp.domain.filters import DEFAULT_VISA_NEGATIVE
from jhp.scoring.permits import find_permit_refusal
from jhp.scoring.requirements import Check, HardChecks
from jhp.scoring.schema import quote_in

GateName = Literal["eligibility", "language", "location", "work_auth"]
GATE_NAMES: tuple[GateName, ...] = ("eligibility", "language", "location", "work_auth")
# Gate FLAGs that hold a job back for the user's review. work_auth is excluded on purpose: sponsorship is
# routinely unstated, so flagging it would stop almost everything; it stays visible in the stored gates.
REVIEW_GATES: tuple[GateName, ...] = ("eligibility", "language", "location")
Verdict = Literal["PASS", "FAIL", "FLAG"]

LANGUAGE_NAMES: dict[str, tuple[str, ...]] = {
    "en": ("english",), "ar": ("arabic",), "fr": ("french", "francais"), "de": ("german", "deutsch"),
    "es": ("spanish", "espanol"), "pt": ("portuguese",), "it": ("italian",), "nl": ("dutch",), "pl": ("polish",),
    "ru": ("russian",), "tr": ("turkish",), "hi": ("hindi",), "ur": ("urdu",), "zh": ("chinese", "mandarin"),
    "ja": ("japanese",), "ko": ("korean",), "sv": ("swedish",), "da": ("danish",), "no": ("norwegian",),
    "fi": ("finnish",), "he": ("hebrew",), "fa": ("persian", "farsi"), "id": ("indonesian",), "vi": ("vietnamese",),
    "th": ("thai",), "ro": ("romanian",), "cs": ("czech",), "el": ("greek",), "uk": ("ukrainian",),
}
# A PASS on work authorisation for a candidate who needs a permit must quote real wording about it.
PERMIT_QUOTE_MIN_CHARS = 12
PERMIT_WORDS = re.compile(
    r"visa|sponsor|right to work|work permit|work authori[sz]|authori[sz]ed to work|eligib|citizen|resident|"
    r"immigration|relocation support|employment pass|"
    "\u062a\u0623\u0634\u064a\u0631|\u0643\u0641\u0627\u0644|\u062a\u0635\u0631\u064a\u062d \u0639\u0645\u0644|"
    "\u0625\u0642\u0627\u0645|\u0627\u0642\u0627\u0645|\u0645\u0648\u0627\u0637\u0646|\u062c\u0646\u0633\u064a|"
    "\u062d\u0642 \u0627\u0644\u0639\u0645\u0644",
    re.I,
)
_NAME_TO_CODE = {name: code for code, names in LANGUAGE_NAMES.items() for name in (code, *names)}


@dataclass(frozen=True)
class ResolvedGate:
    verdict: Verdict
    note: str
    quote: str | None
    verified: bool  # a quote that occurs in the posting backs this verdict
    source: Literal["model", "code"]


@dataclass(frozen=True)
class ResolvedGates:
    gates: dict[str, ResolvedGate]
    missing_languages: tuple[str, ...] = ()

    @property
    def failed(self) -> tuple[str, ...]:
        return tuple(n for n, g in self.gates.items() if g.verdict == "FAIL")

    @property
    def flagged(self) -> tuple[str, ...]:
        return tuple(n for n, g in self.gates.items() if g.verdict == "FLAG")

    @property
    def held(self) -> tuple[str, ...]:
        """Flags that need the user's decision. An eligibility flag without a quote is silence, not a restriction."""
        return tuple(n for n in self.flagged if n in REVIEW_GATES and (n != "eligibility" or self.gates[n].verified))

    @property
    def vetoed(self) -> bool:
        return bool(self.failed)

    def as_json(self) -> dict[str, dict[str, object]]:
        return {n: {"verdict": g.verdict, "note": g.note, "quote": g.quote, "verified": g.verified, "source": g.source}
                for n, g in self.gates.items()}


def language_code(text: str) -> str:
    """'English (C1)', 'EN', 'english' -> 'en'. Unknown names fall back to their lower-cased first word."""
    word = re.split(r"[\s(,;/:-]+", (text or "").strip().lower(), maxsplit=1)[0]
    return _NAME_TO_CODE.get(word, word)


def declared_languages(profile: Profile) -> frozenset[str]:
    return frozenset(c for c in (language_code(x) for x in profile.languages) if c)


def _language_named_in(code: str, posting_text: str) -> bool:
    lower = posting_text.casefold()
    names = LANGUAGE_NAMES.get(code, (code,))
    return any(re.search(rf"\b{re.escape(n)}\b", lower) for n in names if len(n) > 2)


def _needs_permit(profile: Profile) -> bool:
    return bool(profile.visa and profile.visa.strip()) or bool(profile.hard_filters.get("needs_visa_sponsorship"))


# Wording that contains a permit word but is not permission: refusals, payment cards, "no visa needed to apply".
NOT_PERMISSION = re.compile(
    r"visa\s+(?:card|debit|credit|payments?|mastercard)|\b(?:no|without)\s+visa\b|visa\b[^.\n]{0,30}\bto apply\b|"
    r"not\s+(?:required|needed|necessary)|cannot|can[\u2019']t|unable|do(?:es)? not|don[\u2019']t|doesn[\u2019']t|"
    r"citizens? (?:and|or) (?:permanent )?residents? only|must be a citizen|only (?:citizens|residents)",
    re.I,
)


def _permit_quote_ok(quote: str | None, verified: bool) -> bool:
    """A verified quote of real length that talks about work authorisation and does not refuse or misuse the words."""
    if not (verified and quote and len(quote.strip()) >= PERMIT_QUOTE_MIN_CHARS and PERMIT_WORDS.search(quote)):
        return False
    lowered = quote.lower()
    return not (NOT_PERMISSION.search(quote) or any(k in lowered for k in DEFAULT_VISA_NEGATIVE))


def _model_gate(name: str, evaluation: Evaluation, posting_text: str, needs_permit: bool, refusal: str | None) -> ResolvedGate:
    gate = getattr(evaluation.gates, name)
    verified = quote_in(gate.quote, posting_text)
    verdict: Verdict = gate.verdict
    note = gate.note
    if verdict == "FAIL" and not verified:
        verdict, note = "FLAG", f"unverified FAIL (no quote found in the posting): {note}"[:200]
    elif verdict == "PASS" and needs_permit and name in ("eligibility", "work_auth"):
        # an "offer" cut out of the refusing sentence itself ("provide visa sponsorship") is not an offer
        quote_ok = _permit_quote_ok(gate.quote, verified) and not (refusal and quote_in(gate.quote, refusal))
        if refusal and (name == "eligibility" or not quote_ok):
            return ResolvedGate("FLAG", "the posting restricts who may work there or refuses sponsorship", refusal, True, "code")
        if not quote_ok:
            verified = False
            if name == "work_auth":
                verdict, note = "FLAG", "the posting does not say whether it sponsors a work permit"
    if name == "eligibility" and verdict == "FLAG" and not verified and refusal:
        return ResolvedGate("FLAG", note, refusal, True, "code")
    return ResolvedGate(verdict, note, gate.quote if verified else None, verified, "model")


def _hard_gate(check: Check | None) -> ResolvedGate:
    if check is None:
        return ResolvedGate("PASS", "not stated", None, False, "code")
    return ResolvedGate(check.verdict, check.note[:200], check.quote, True, "code")


def resolve_gates(evaluation: Evaluation, *, posting_text: str, profile: Profile, location_reason: str | None,
                  visa_signal: Literal["positive", "negative", "none"], hard: HardChecks | None = None) -> ResolvedGates:
    needs_permit = _needs_permit(profile)
    refusal = find_permit_refusal(posting_text)
    gates = {name: _model_gate(name, evaluation, posting_text, needs_permit, refusal) for name in GATE_NAMES}

    # language: requirements vs declared languages
    declared = declared_languages(profile)
    required = {language_code(x) for x in evaluation.gates.language.required if x.strip()}
    missing = tuple(sorted(c for c in required if c not in declared))
    if missing:
        named = [c for c in missing if _language_named_in(c, posting_text)]
        if named and declared:
            gates["language"] = ResolvedGate(
                "FAIL", f"posting requires {', '.join(named)}, not declared in the profile"[:200],
                gates["language"].quote, True, "code")
        elif gates["language"].verdict == "PASS":
            gates["language"] = ResolvedGate("FLAG", "language requirement could not be checked against the profile",
                                             None, False, "code")

    # location: the deterministic filter outranks the model
    if location_reason:
        gates["location"] = ResolvedGate("FAIL", f"location filter: {location_reason}", None, True, "code")

    # work authorisation: sponsorship keywords for a candidate who needs it
    if needs_permit and visa_signal == "negative":
        gates["work_auth"] = ResolvedGate("FAIL", "posting says it does not sponsor", gates["work_auth"].quote, True, "code")
    gates["experience"], gates["education"] = (_hard_gate(c) for c in ((hard.experience, hard.education) if hard else (None, None)))
    return ResolvedGates(gates, missing)

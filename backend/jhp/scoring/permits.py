"""Does the posting explicitly refuse sponsorship or restrict who may work there? Decided from its wording, in code.

Absence of information is not a statement. Most postings never mention visas, so silence must neither cost points nor
hold a job back; an explicit refusal must do so even when the model overlooks it. This module is the one place that
tells the two apart. It reads one sentence at a time, so words from unrelated sentences never combine.

It knows English and some Arabic wording. A refusal in another language is not recognised here; the model's own gate
FAIL with a quote that occurs in the posting still skips such a job (gates.py).
"""
from __future__ import annotations

import re

from jhp.domain.filters import DEFAULT_VISA_NEGATIVE
from jhp.scoring.schema import fold_for_match

QUOTE_MAX_CHARS = 400  # contracts.models.Gate.quote
# A sentence ends at a newline, a bullet, or punctuation followed by something that is not a lower-case letter
# (so "a U.S. citizen" stays whole).
_SENTENCE_END = re.compile(r"[\r\n\u2022]+|(?<=[.!?;\u061f])\s+(?=[^a-z\s])")

_WORD = r"(?:[^\s,:]+\s+)"  # one word inside a clause: a comma or colon ends the clause
_NOT = r"(?:not|without|unable|cannot|never|(?:ca|wo|do|does|is|are)n't)"
_PERMIT = r"(?:visas?|work permits?|(?:residence|residency) (?:visas?|permits?))"
_PEOPLE = r"(?:citizens?|nationals?|emiratis?|permanent residents?)"
_REFUSAL = re.compile("|".join((
    # "we do not currently offer visa sponsorship", "unable to sponsor", "cannot require a visa"
    rf"\b{_NOT}\s+{_WORD}{{0,5}}(?:sponsor\w*|{_PERMIT}\b(?!\s+status))",
    r"\bno\s+(?:(?:visa|work|permit|employer|employment)\s+){0,2}sponsorship",
    # "sponsorship is not available", "Visa sponsorship: not available", "work permits cannot be provided"
    rf"\b(?:sponsorship|{_PERMIT})(?:\s*[:-])?\s+{_WORD}{{0,2}}(?:{_NOT}|unavailable)\b(?:\s+be)?"
    r"(?:\s+(?:available|provided|offered|possible|supported|included|considered)|(?<=unavailable))",
    # "must have the right to work", "must already be authorized to work", "must hold a valid residence visa"
    rf"\b(?:must|need to|required to|should|already)\s+{_WORD}{{0,6}}(?:right to work|authori[sz]ed to work|work authori[sz]ation)",
    rf"\b(?:must|need to|required to|should|already)\s+(?:already\s+)?(?:have|hold|possess)\s+{_WORD}{{0,4}}{_PERMIT}\b",
    rf"\bown\s+{_PERMIT}\b",
    # "must be a citizen of", "UAE nationals only", "open only to Saudi nationals", "restricted to EU citizens"
    rf"\bmust be (?:an? )?{_WORD}{{0,2}}{_PEOPLE}(?=\s+(?:of|or|and|with|to|in|only)\b|\W*$)",
    rf"\b{_PEOPLE}\s+only\b",
    rf"\b(?:only|exclusively|restricted|limited|reserved)\s+(?:(?:open|available)\s+)?(?:to|for)\s+{_WORD}{{0,3}}{_PEOPLE}\b",
    rf"\bonly\s+{_WORD}{{0,2}}{_PEOPLE}\s+(?:may|can|will|are|should)\b",
    # Arabic: "we do not offer sponsorship / a visa", "for citizens only"
    "\\b(?:\u0644\u0627|\u0644\u0646|\u0628\u062f\u0648\u0646|\u062f\u0648\u0646)\\s+" + _WORD + "{0,4}\\S*(?:\u0643\u0641\u0627\u0644|\u062a\u0623\u0634\u064a\u0631)",
    "\u0644\u0644\u0645\u0648\u0627\u0637\u0646\u064a\u0646\\s+" + _WORD + "{0,3}\u0641\u0642\u0637",
)))
# Negated wording that refuses nothing: "not only do we sponsor", "we do not require a work permit", "we can't sponsor
# visas for every role" (the usual footnote of an employer that does sponsor).
_HARMLESS = re.compile(
    rf"\bnot only\b|\b(?:we|you)\s+(?:do not|don't|will not|won't)\s+(?:need|require)\b|"
    rf"\b(?:sponsorship|{_PERMIT})\s+(?:is |are )?(?:not )?(?:needed|required|necessary)\b|\bdiscriminat|\bfor (?:every|all) (?:roles?|candidates?|positions?)\b")


def find_permit_refusal(text: str | None) -> str | None:
    """The first sentence of `text` that refuses sponsorship or limits the job to people who already may work there,
    as written (cut to the contract's quote length), or None when the text says nothing of the kind."""
    for sentence in _SENTENCE_END.split(text or ""):
        folded = fold_for_match(sentence)
        if any(k in folded for k in DEFAULT_VISA_NEGATIVE) or (_REFUSAL.search(folded) and not _HARMLESS.search(folded)):
            return sentence.strip()[:QUOTE_MAX_CHARS]
    return None

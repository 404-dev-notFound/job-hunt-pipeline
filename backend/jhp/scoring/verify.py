"""What the model claims about the candidate, checked against the confirmed facts.

A model can answer "yes" to anything, so a claim counts only with the id of a fact that the fact sheet shows:

* a requirement matched `yes` or `partial` without such an id becomes `unknown` (note `unsupported_match`);
* a strength without one is removed (note `unsupported_strength`): it would be shown as the reason to apply;
* ids that are not on the sheet are dropped, whatever else the entry says.

Code can check that a cited fact exists and is confirmed, not that it really proves the claim; years, degree and
leadership are therefore compared again in requirements.py.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from contracts.models import Requirement, StrengthGap, VerificationNote

from jhp.scoring.factsheet import FactSheet

NOTE_TEXT_MAX = 200


@dataclass(frozen=True)
class VerifiedClaims:
    requirements: tuple[Requirement, ...]
    strengths: tuple[StrengthGap, ...]
    notes: tuple[VerificationNote, ...]


def _note(code: str, about: str, why: str) -> VerificationNote:
    return VerificationNote(code=code, note=f"{about[:NOTE_TEXT_MAX]}: {why}")


def verify_claims(requirements: Sequence[Requirement], strengths: Sequence[StrengthGap], sheet: FactSheet) -> VerifiedClaims:
    notes: list[VerificationNote] = []
    checked: list[Requirement] = []
    for req in requirements:
        ids = [i for i in dict.fromkeys(req.fact_ids) if i in sheet.ids]
        match = req.match
        if match in ("yes", "partial") and not ids:
            match = "unknown"
            notes.append(_note("unsupported_match", req.requirement, "no confirmed fact was cited"))
        checked.append(req.model_copy(update={"match": match, "fact_ids": ids}))
    kept: list[StrengthGap] = []
    for strength in strengths:
        ids = [i for i in dict.fromkeys(strength.fact_ids) if i in sheet.ids]
        if ids:
            kept.append(strength.model_copy(update={"fact_ids": ids}))
        else:
            notes.append(_note("unsupported_strength", strength.text, "no confirmed fact was cited"))
    return VerifiedClaims(tuple(checked), tuple(kept), tuple(notes))

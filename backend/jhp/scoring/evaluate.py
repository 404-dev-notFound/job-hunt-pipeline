"""Turn a model Evaluation into a stored score: verify quotes, apply gates, compute the number in code.

The model supplies per-dimension 0-100 scores, evidence quotes, gate verdicts, requirements and flags. Here:

* every evidence quote must occur in the posting (source "jd") or in the profile brief (source "profile");
  a quote that does not is dropped, and a dimension left without evidence becomes `unknown` (capped, not rewarded);
* what the model says about the candidate counts only with a confirmed fact behind it (verify.py), and the two dimensions
  about the candidate (skills_match, experience_level) need a verified quote of the fact sheet: the posting saying "12
  years" is no evidence that the candidate has them;
* an `inferred` requirement can never be critical or high, and a hard risk flag without a verifying quote is
  only soft (nothing inferred can produce a hard stop);
* years, degree and leadership the posting states are compared with the confirmed facts in code (requirements.py), which
  overrules the model; unmet or unproven critical requirements cap the number (caps.py);
* what the posting does not say costs nothing: undisclosed pay is information only, and "visa not offered" costs
  points only with a verified quote that really refuses sponsorship (counts_as_penalty);
* fit_100 / score_5 / band come from weights.compute_fit and bands, never from the model;
* gates resolve through gates.resolve_gates; a failed gate, hard flag, suspicious legitimacy or a high-severity
  guard result changes the verdict, never the number;
* model prose that will be shown (fit summary, gaps) is stripped of links, e-mail addresses and invisible
  characters, so a posting cannot plant a clickable lure in the UI through the model.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Literal

from contracts.models import (
    Evaluation, Profile, Requirement, RiskFlag, ScoreRecord, StrengthGap, Verification, VerificationNote, VerifiedEvaluation,
)

from jhp.scoring.bands import band_for_fit, score_5, verdict_for
from jhp.scoring.caps import critical_unknown, score_cap
from jhp.scoring.factsheet import FactSheet
from jhp.scoring.gates import ResolvedGates, resolve_gates
from jhp.scoring.permits import find_permit_refusal
from jhp.scoring.requirements import HardChecks, run_hard_checks
from jhp.scoring.schema import quote_in
from jhp.scoring.verify import verify_claims
from jhp.scoring.weights import (
    DIMENSIONS,
    INFORMATION_ONLY_FLAGS,
    RUBRIC_VERSION,
    UNKNOWN_EVIDENCE_CAP,
    ScoreInputError,
    comp_is_known,
    compute_fit,
    resolve_weights,
)
from jhp.security import posting_guard

SUMMARY_MAX = 600
CANDIDATE_DIMENSIONS = frozenset({"skills_match", "experience_level"})  # judged against the candidate, not the posting alone
_URL = re.compile(r"(?:https?://|www\.)\S+", re.I)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


@dataclass(frozen=True)
class EvalContext:
    posting_text: str  # the guarded description the model saw
    profile: Profile
    profile_brief: str  # the trusted profile text the model saw (quote source "profile")
    sheet: FactSheet = FactSheet()  # the confirmed facts the model saw, and the values computed from them
    location_reason: str | None = None
    visa_signal: Literal["positive", "negative", "none"] = "none"
    guard_severity: Literal["none", "low", "medium", "high"] = "none"


@dataclass(frozen=True)
class EvaluationResult:
    record: ScoreRecord
    gates: ResolvedGates
    risk_flags: tuple[RiskFlag, ...]
    legitimacy_tier: str
    review_required: bool
    dropped_quotes: int
    dimensions: dict[str, tuple[int, str]]
    fit_summary: str
    gaps: str
    posting_text: str = ""  # what the quotes were verified against (the guarded description and the profile brief)
    profile_brief: str = ""
    requirements: tuple[Requirement, ...] = ()  # as verified in code
    strengths: tuple[StrengthGap, ...] = ()
    verification: Verification = field(default_factory=Verification)


def sanitize_model_text(text: str, limit: int = SUMMARY_MAX) -> str:
    cleaned, _ = posting_guard.clean_text(text or "")
    cleaned = _EMAIL.sub("[address removed]", _URL.sub("[link removed]", cleaned))
    return re.sub(r"\s+", " ", cleaned).strip()[:limit]


def verify_dimensions(evaluation: Evaluation, posting_text: str, profile_brief: str,
                      sheet: FactSheet) -> tuple[dict[str, tuple[int, str]], int]:
    """dimension -> (score, evidence level), the level computed HERE from verified quotes, never taken from the model.

    * a dimension with no quote that occurs in its stated source is `unknown` (score capped, never rewarded);
    * a dimension about the candidate with no verified quote of the fact sheet is `unknown` as well;
    * a dimension with a verified quote is `supported` or `partial` as the model says (`unknown` claims count as partial);
    * a dimension the model left out counts as `unknown` at the cap, it is not renormalised away (compensation is
      handled separately: it is dropped only when the posting advertises no pay);
    * two entries for one dimension are rejected (ScoreInputError, the caller reports bad_output).
    """
    dropped_total = 0
    out: dict[str, tuple[int, str]] = {}
    for dim in evaluation.dimensions:
        if dim.id in out:
            raise ScoreInputError(f"duplicate dimension {dim.id!r}")
        kept = [e for e in dim.evidence if quote_in(e.quote, posting_text if e.source == "jd" else profile_brief)]
        dropped_total += len(dim.evidence) - len(kept)
        proven = dim.id not in CANDIDATE_DIMENSIONS or any(e.source == "profile" and quote_in(e.quote, sheet.text) for e in kept)
        if not kept or not proven:
            level = "unknown"
        else:
            level = dim.evidence_level if dim.evidence_level in ("supported", "partial") else "partial"
            if len(kept) < len(dim.evidence) and level == "supported":
                level = "partial"
        out[dim.id] = (dim.score_0_100, level)
    for dim_id in DIMENSIONS:
        out.setdefault(dim_id, (UNKNOWN_EVIDENCE_CAP, "unknown"))
    return out, dropped_total


def verify_flags(evaluation: Evaluation, posting_text: str, hard: HardChecks) -> tuple[RiskFlag, ...]:
    """A hard flag needs a quote that occurs in the posting; otherwise it is downgraded to soft. Undisclosed pay is
    never hard: it is missing information, not a problem with the job. Neither is a seniority mismatch when code compared the
    stated years with the confirmed facts and found them inside the tolerance."""
    never_hard = INFORMATION_ONLY_FLAGS | ({"seniority_mismatch"} if _years_within_tolerance(hard) else frozenset())
    flags: list[RiskFlag] = []
    for flag in evaluation.risk_flags:
        if flag.severity == "hard" and (flag.code in never_hard or not quote_in(flag.quote, posting_text)):
            flag = replace_flag(flag, "soft")
        flags.append(flag)
    return tuple(flags)


def _years_within_tolerance(hard: HardChecks) -> bool:
    """The posting states years, code compared them with the confirmed facts, and they are not a reason to say no."""
    return hard.experience is not None and hard.experience.verdict != "FAIL"


def counts_as_penalty(flag: RiskFlag, posting_text: str, hard: HardChecks) -> bool:
    """Whether a soft flag costs points. Models raise the visa and pay flags when a posting merely says nothing, so
    those two never count on the model's word alone. Nor does a seniority mismatch when code found the stated years inside
    the tolerance: the shortfall is already in the experience_level score and must not be charged twice."""
    if flag.severity != "soft" or flag.code in INFORMATION_ONLY_FLAGS:
        return False
    if flag.code == "seniority_mismatch" and _years_within_tolerance(hard):
        return False
    if flag.code == "visa_not_offered":
        return quote_in(flag.quote, posting_text) and find_permit_refusal(flag.quote) is not None
    return True


def replace_flag(flag: RiskFlag, severity: Literal["hard", "soft"]) -> RiskFlag:
    return RiskFlag(code=flag.code, severity=severity, quote=flag.quote)


def cap_requirements(evaluation: Evaluation) -> list[Requirement]:
    """The requirements with the code caps: an `inferred` one is never critical or high."""
    out = []
    for req in evaluation.requirements:
        importance = req.importance
        if req.evidence_tier == "inferred" and importance in ("critical", "high"):
            importance = "meaningful"
        out.append(req.model_copy(update={"importance": importance}))
    return out


def verified_evaluation(evaluation: Evaluation, outcome: EvaluationResult) -> VerifiedEvaluation:
    """The model's Evaluation as stored and shown (GET /api/jobs/{id}/evaluation): what the code verified, not what
    the model claimed. Evidence keeps only quotes that occur in their source, evidence levels are the ones computed in
    verify_dimensions, gates are the resolved ones (so the page shows why a job is held), risk flags and
    requirements are the checked ones, strengths are only those a confirmed fact supports, `verification` says what was
    changed and why, and model prose is stripped of links and addresses. Quotes stay posting text: they are only ever shown as data."""
    posting_text, profile_brief = outcome.posting_text, outcome.profile_brief
    dimensions = []
    for dim in evaluation.dimensions:
        kept = [e for e in dim.evidence if quote_in(e.quote, posting_text if e.source == "jd" else profile_brief)]
        level = outcome.dimensions[dim.id][1]
        dimensions.append(dim.model_copy(update={
            "evidence": kept, "evidence_level": level, "rationale": sanitize_model_text(dim.rationale, 240)}))
    gates = evaluation.gates.model_dump(mode="json")
    resolved = {name: {**gates.get(name, {}), "verdict": gate.verdict, "note": sanitize_model_text(gate.note, 200), "quote": gate.quote}
                for name, gate in outcome.gates.gates.items()}
    strengths, gaps = ([item.model_copy(update={"text": sanitize_model_text(item.text, 240) or "n/a"}) for item in items]
                       for items in (outcome.strengths, evaluation.gaps))
    return VerifiedEvaluation.model_validate({
        **evaluation.model_dump(mode="json"),
        "gates": resolved,
        "dimensions": [d.model_dump(mode="json") for d in dimensions],
        "requirements": [r.model_dump(mode="json") for r in outcome.requirements],
        "risk_flags": [f.model_dump(mode="json") for f in outcome.risk_flags],
        "strengths": [x.model_dump(mode="json") for x in strengths],
        "gaps": [x.model_dump(mode="json") for x in gaps],
        "verification": outcome.verification.model_dump(mode="json"),
    })


def _confidence(dimensions: dict[str, tuple[int, str]], dropped: int, guard: str) -> Literal["high", "medium", "low"]:
    supported = sum(1 for _, level in dimensions.values() if level == "supported")
    rank = 2 if supported >= 4 else 1 if supported >= 2 else 0
    if dropped:
        rank -= 1
    if guard in ("medium", "high"):
        rank = min(rank, 1)
    return ("low", "medium", "high")[max(0, rank)]


def overrule(requirements: Sequence[Requirement], hard: HardChecks) -> tuple[list[Requirement], list[VerificationNote]]:
    """The hard checks have the last word: a failed one makes the match `no`, a flagged one is at most `partial`.
    A `no` that cites confirmed facts means "the right kind of work, but too short"; code compares the length, so inside
    the tolerance that is `partial`. A `no` without facts (no such work at all) stands."""
    out, notes = [], []
    for req, found in zip(requirements, hard.by_requirement, strict=True):
        match = req.match
        if found is not None and found.verdict == "FAIL":
            match = "no"
        elif found is not None and found.verdict == "FLAG" and match == "yes":
            match = "partial"
        elif found is not None and found.kind == "experience" and match == "no" and req.fact_ids:
            match = "partial"
        if match != req.match:
            notes.append(VerificationNote(code="hard_check", note=found.note[:300]))
        out.append(req.model_copy(update={"match": match}))
    return out, notes


def _verification(sheet: FactSheet, cap: int | None, notes: Iterable[VerificationNote]) -> Verification:
    cleaned = [n.model_copy(update={"note": sanitize_model_text(n.note, 300)}) for n in notes]
    return Verification(total_months=sheet.total_months, professional_months=sheet.professional_months,
                        internship_months=sheet.internship_months, highest_degree=sheet.highest_degree, score_cap=cap, notes=cleaned)


def score_evaluation(evaluation: Evaluation, ctx: EvalContext) -> EvaluationResult:
    dimensions, dropped = verify_dimensions(evaluation, ctx.posting_text, ctx.profile_brief, ctx.sheet)
    claims = verify_claims(cap_requirements(evaluation), evaluation.strengths, ctx.sheet)
    hard = run_hard_checks(claims.requirements, ctx.posting_text, ctx.sheet)
    flags = verify_flags(evaluation, ctx.posting_text, hard)
    requirements, overruled = overrule(claims.requirements, hard)
    cap = score_cap(requirements, ctx.posting_text, hard_failed=bool(hard.failed))
    soft = len({f.code for f in flags if counts_as_penalty(f, ctx.posting_text, hard)})
    weights = resolve_weights(ctx.profile.rubric_weights)
    drop = frozenset() if comp_is_known(evaluation, {k: v[1] for k, v in dimensions.items()}) else frozenset({"compensation"})
    fit = compute_fit(dimensions, weights, drop=drop, soft_flags=soft)
    fit_100 = fit.fit_100 if cap is None else min(fit.fit_100, cap)
    gates = resolve_gates(evaluation, posting_text=ctx.posting_text, profile=ctx.profile,
                          location_reason=ctx.location_reason, visa_signal=ctx.visa_signal, hard=hard)
    confidence = _confidence(dimensions, dropped, ctx.guard_severity)
    if confidence == "high" and critical_unknown(requirements, ctx.posting_text):
        confidence = "medium"
    review = ctx.guard_severity == "high" or bool(gates.held)
    band, verdict = verdict_for(
        band_for_fit(fit_100),
        gate_failed=gates.vetoed,
        hard_flag=any(f.severity == "hard" for f in flags),
        suspicious=evaluation.legitimacy.tier == "suspicious",
        review=review,
        low_confidence=confidence == "low",
    )
    record = ScoreRecord(fit_100=fit_100, score_5=score_5(fit_100), band=band, verdict=verdict,
                         confidence=confidence, penalties=fit.penalties, weights_used=fit.weights_used)
    return EvaluationResult(
        record=record, gates=gates, risk_flags=flags, legitimacy_tier=evaluation.legitimacy.tier,
        review_required=review, dropped_quotes=dropped, dimensions=dimensions,
        fit_summary=sanitize_model_text("; ".join(s.text for s in claims.strengths)),
        gaps=sanitize_model_text("; ".join([*(c.note for c in hard.failed), *(g.text for g in evaluation.gaps)])),
        posting_text=ctx.posting_text, profile_brief=ctx.profile_brief, requirements=tuple(requirements), strengths=claims.strengths,
        verification=_verification(ctx.sheet, cap, [*claims.notes, *overruled]),
    )


__all__ = ["RUBRIC_VERSION", "EvalContext", "EvaluationResult", "cap_requirements", "sanitize_model_text", "score_evaluation",
           "verified_evaluation"]

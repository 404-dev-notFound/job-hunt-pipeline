"""The "union of three sources" grounding rule (ai-job-search apply.md Step 2/3, ported with a code check).

A claim in a draft may rest on (1) the user's confirmed facts, (2) the user's base CV text, (3) the user's profile
text. The job posting is not a source of claims about the candidate: its company and role names may be mentioned and
its numbers may be cited only inside a requirement clause ("the role asks for 5 years").
"""
from __future__ import annotations

from collections.abc import Sequence

from contracts.models import FactCard, Profile

from jhp.cv.fact_gate import Grounding, fact_text
from jhp.cv.latex_text import latex_to_text


def profile_text(profile: Profile) -> str:
    parts = [profile.headline or "", profile.summary or "", *profile.target_titles, *profile.languages]
    return "\n".join(p for p in parts if p)


def union_grounding(confirmed: Sequence[FactCard], base_cv_tex: str | None, profile: Profile, *, company: str, role: str,
                    posting_text: str, extra_entities: str = "") -> Grounding:
    sources = [fact_text(c) for c in confirmed]
    if base_cv_tex:
        sources.append(latex_to_text(base_cv_tex))
    sources.append(profile_text(profile))
    return Grounding("\n".join(sources), entity_text=f"{company} {role} {extra_entities}", posting_text=posting_text)

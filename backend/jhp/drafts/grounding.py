"""The "union of three sources" grounding rule (ai-job-search apply.md Step 2/3, ported with a code check).

A claim in a draft may rest on (1) the user's confirmed facts, (2) the user's base CV text, (3) the user's profile
text. The job posting is not a source of claims about the candidate: its company and role names may be mentioned and
its numbers may be cited only inside a requirement clause ("the role asks for 5 years").
"""
from __future__ import annotations

import re
from collections.abc import Sequence

from contracts.models import FactCard, Profile

from jhp.cv.fact_gate import Grounding, fact_text
from jhp.cv.latex_text import latex_to_text


def profile_text(profile: Profile) -> str:
    # target_titles are roles the user WANTS, not roles held: they are not evidence about the candidate
    parts = [profile.headline or "", profile.summary or "", *profile.languages]
    return "\n".join(p for p in parts if p)


_ASIDE = re.compile(r"\s*\([^()]*\)")
_GENERIC_ENDING = re.compile(r"[\s,]+(?:group|inc|ltd|limited|llc|plc|gmbh|corp|corporation|co)\.?$", re.IGNORECASE)


def company_names(company: str) -> tuple[str, ...]:
    """The name as stored and as a person writes it: "Acme Group (jobs.acme.example)" is also "Acme Group" and "Acme"."""
    short = _ASIDE.sub("", company).strip()
    return tuple(dict.fromkeys(name for name in (company, short, _GENERIC_ENDING.sub("", short)) if name))


def union_grounding(confirmed: Sequence[FactCard], base_cv_tex: str | None, profile: Profile, *, company: str, role: str,
                    posting_text: str, extra_entities: str = "") -> Grounding:
    sources = [fact_text(c) for c in confirmed]
    if base_cv_tex:
        sources.append(latex_to_text(base_cv_tex))
    sources.append(profile_text(profile))
    names = tuple(t for t in extra_entities.split() if len(t) > 1)  # the contact's own name and title words
    return Grounding("\n".join(sources), entity_phrases=(*company_names(company), role, extra_entities.strip(), *names), posting_text=posting_text,
                     allow_posting_numbers=True)

"""Download names of a job's CV: `Firstname_Lastname_Company_Role`, ASCII letters, digits and underscores only."""
from __future__ import annotations

import re
import unicodedata

PART_MAX = 40


def _part(text: str) -> str:
    plain = unicodedata.normalize("NFKD", re.sub(r"\([^()]*\)", " ", text)).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^A-Za-z0-9]+", "_", plain).strip("_")[:PART_MAX].strip("_")


def cv_file_stem(name: str, company: str, role: str) -> str:
    """Company and role come from a posting, so everything outside [A-Za-z0-9] is dropped before it reaches a path."""
    return "_".join(p for p in map(_part, (name, company, role)) if p) or "CV"

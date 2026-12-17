"""Application folder naming shared with WP6 (applications/<job-id>-<company>-<role>)."""
from __future__ import annotations

import re

try:
    from jhp.pipeline.folders import application_folder
except ImportError:  # WP6 not merged yet: identical convention, replaced by its function once it lands
    _BAD = re.compile(r"[^a-z0-9]+")

    def _slug(text: str) -> str:
        return _BAD.sub("-", text.lower()).strip("-")[:32].strip("-") or "x"

    def application_folder(job_id: str, company: str, role: str) -> str:
        """Workspace-relative POSIX path of the job's folder."""
        return f"applications/{job_id}-{_slug(company)}-{_slug(role)}"

__all__ = ["application_folder"]

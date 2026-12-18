"""Application folder convention shared with WP5 (cv, drafts): applications/<job-id>-<company>-<role>."""
from __future__ import annotations

import re
from pathlib import Path

_SLUG_BAD = re.compile(r"[^a-z0-9]+")
SLUG_MAX = 32
APPLICATIONS_DIR = "applications"


def slug(text: str) -> str:
    cleaned = _SLUG_BAD.sub("-", text.lower()).strip("-")[:SLUG_MAX].strip("-")
    return cleaned or "x"


def application_folder_name(job_id: str, company: str, role: str) -> str:
    return f"{job_id}-{slug(company)}-{slug(role)}"


def application_folder(job_id: str, company: str, role: str) -> str:
    """Workspace-relative POSIX path of the job's folder."""
    return f"{APPLICATIONS_DIR}/{application_folder_name(job_id, company, role)}"


def ensure_folder(workspace: Path, relative: str) -> Path:
    """Create the folder under the workspace; refuses anything that resolves outside it."""
    root = workspace.resolve()
    target = (root / relative).resolve()
    if root != target and root not in target.parents:
        raise ValueError("folder escapes the workspace")
    target.mkdir(parents=True, exist_ok=True)
    return target

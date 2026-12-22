"""Repository errors; routers map them to HTTP status codes."""
from __future__ import annotations


class NotFoundError(LookupError):
    """The job, contact or document does not exist."""


class ConflictError(ValueError):
    """The change conflicts with the current state (for example a third contact)."""

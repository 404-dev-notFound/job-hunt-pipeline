"""GET /api/usage (WP4). Read-only; the UsageService is bound by jhp/wiring.py (dependency override)."""
from __future__ import annotations

from typing import Annotated

from contracts.models import UsageSummary
from fastapi import APIRouter, Depends, HTTPException

from jhp.llm.usage import UsageService

router = APIRouter()


def get_usage_service() -> UsageService:
    raise HTTPException(status_code=503, detail="usage service is not wired")


@router.get("/api/usage", response_model=UsageSummary)
def read_usage(service: Annotated[UsageService, Depends(get_usage_service)]) -> UsageSummary:
    return service.summary()

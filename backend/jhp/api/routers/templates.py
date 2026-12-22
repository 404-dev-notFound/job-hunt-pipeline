"""GET /api/templates (WP8): the job-type templates plus the 'Other' placeholder."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from contracts.api_models import JobTypeTemplate
from jhp.onboarding.deps import get_service
from jhp.onboarding.http import OnboardingRoute
from jhp.onboarding.wizard import WizardService

router = APIRouter(route_class=OnboardingRoute, tags=["WP8"])


@router.get("/api/templates", response_model=list[JobTypeTemplate], operation_id="get_api_templates")
def list_templates(service: Annotated[WizardService, Depends(get_service)]) -> list[JobTypeTemplate]:
    return service.templates()

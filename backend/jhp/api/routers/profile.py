"""GET/PUT /api/profile (WP8). `version` and `base_cv_document_id` are server-owned (ProfileUpdate has no such fields)."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from contracts.models import Profile, ProfileUpdate
from jhp.onboarding.deps import get_service
from jhp.onboarding.http import OnboardingRoute
from jhp.onboarding.wizard import WizardService

router = APIRouter(route_class=OnboardingRoute, tags=["WP8"])
Service = Annotated[WizardService, Depends(get_service)]


@router.get("/api/profile", response_model=Profile, operation_id="get_api_profile")
def read_profile(service: Service) -> Profile:
    return service.get_profile()


@router.put("/api/profile", response_model=Profile, operation_id="put_api_profile")
def save_profile(body: ProfileUpdate, service: Service) -> Profile:
    return service.save_profile(body)

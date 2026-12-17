"""GET/PUT /api/wizard, POST /api/wizard/test-ai and /test-apollo (WP8)."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from contracts.models import TaskRef, WizardState
from jhp.onboarding.deps import get_service
from jhp.onboarding.http import OnboardingRoute
from jhp.onboarding.wizard import WizardService

router = APIRouter(route_class=OnboardingRoute, tags=["WP8"])
Service = Annotated[WizardService, Depends(get_service)]


@router.get("/api/wizard", response_model=WizardState, operation_id="get_api_wizard")
def read_wizard(service: Service) -> WizardState:
    return service.get_state()


@router.put("/api/wizard", response_model=WizardState, operation_id="put_api_wizard")
def save_wizard(body: WizardState, service: Service) -> WizardState:
    return service.put_state(body)


@router.post("/api/wizard/test-ai", response_model=TaskRef, status_code=202, operation_id="post_api_wizard_test_ai")
def test_ai(service: Service) -> TaskRef:
    return TaskRef(task_id=service.queue_ai_test())


@router.post("/api/wizard/test-apollo", response_model=TaskRef, status_code=202, operation_id="post_api_wizard_test_apollo")
def test_apollo(service: Service) -> TaskRef:
    return TaskRef(task_id=service.queue_apollo_test())

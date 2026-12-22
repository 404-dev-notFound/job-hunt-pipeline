"""FastAPI dependencies: the services opened by the app lifespan (jhp.db.bootstrap)."""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Path, Request

from contracts.models import SecretName
from jhp.db.bootstrap import Services

JobIdParam = Annotated[str, Path(pattern=r"^J-\d{4,}$")]
IntIdParam = Annotated[int, Path(ge=1)]
SecretNameParam = Annotated[SecretName, Path()]


def get_services(request: Request) -> Services:
    services = getattr(request.app.state, "services", None)
    if services is None:
        raise HTTPException(status_code=503, detail="service is starting")
    return services


ServicesDep = Annotated[Services, Depends(get_services)]

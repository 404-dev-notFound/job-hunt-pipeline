"""Secrets API: write-only values, `last4` and status back. Plaintext never leaves the server."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Response

from contracts.compatible import bind_api_key
from contracts.models import SecretInfo, SecretPut
from jhp.api.deps import SecretNameParam, ServicesDep

router = APIRouter()
MAX_SECRET_CHARS = 4096


def _clean_value(raw: str) -> str:
    value = raw.strip()
    if not value or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise HTTPException(status_code=422, detail="value must be a single line of printable text")
    return value


@router.get("/api/secrets", response_model=list[SecretInfo])
def list_secrets(services: ServicesDep) -> list[SecretInfo]:
    return services.secrets.list_info()


@router.put("/api/secrets/{name}", response_model=SecretInfo)
def put_secret(name: SecretNameParam, body: SecretPut, services: ServicesDep) -> SecretInfo:
    value = _clean_value(body.value.get_secret_value())
    if name == "ai:openai_compatible":
        if body.compatible_base_url is None:
            raise HTTPException(status_code=422, detail="enter the API base URL before saving this key")
        value = bind_api_key(value, body.compatible_base_url)
    elif body.compatible_base_url is not None:
        raise HTTPException(status_code=422, detail="only an OpenAI-compatible key uses a base URL")
    services.secrets.put(name, value)
    services.events.append("secret.put", "secret", name)
    return next(info for info in services.secrets.list_info() if info.name == name)


@router.delete("/api/secrets/{name}", status_code=204)
def delete_secret(name: SecretNameParam, services: ServicesDep) -> Response:
    services.secrets.delete(name)
    services.events.append("secret.delete", "secret", name)
    return Response(status_code=204)

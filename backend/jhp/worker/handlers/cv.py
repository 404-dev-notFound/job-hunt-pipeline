"""Task handler for `parse_cv` (queued by POST /api/cv/upload). Registered by jhp.worker.registry via HANDLERS.

The parser needs the LLM router and the render client, which only the wiring layer (WP11) can build: it calls
`configure(factory)` once, or exposes `cv_parser` on the Services bundle. Without either the task fails with
`not_configured` instead of guessing.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from contracts.models import TaskKind

from jhp.cv.parse import CvParser, ParseFailed

try:
    from jhp.worker.registry import TaskFailed
except ImportError:  # registry not present (WP6 unmerged): ParseFailed carries .code itself
    TaskFailed = None

_factory: Callable[[Any], CvParser] | None = None


def configure(factory: Callable[[Any], CvParser] | None) -> None:
    global _factory
    _factory = factory


def _parser(ctx: Any) -> CvParser | None:
    parser = getattr(getattr(ctx, "services", None), "cv_parser", None)
    return parser if parser is not None else (_factory(ctx) if _factory else None)


def _fail(code: str, message: str = "") -> Exception:
    return TaskFailed(code) if TaskFailed is not None else ParseFailed(code, message)


async def handle_parse_cv(ctx: Any, payload: dict[str, Any]) -> dict[str, int]:
    document_id = payload.get("document_id")
    if not isinstance(document_id, int) or isinstance(document_id, bool) or document_id < 1:
        raise _fail("bad_payload")
    parser = _parser(ctx)
    if parser is None:
        raise _fail("not_configured")
    try:
        added = await parser.parse_document(document_id)
    except ParseFailed as err:
        raise _fail(err.code, str(err)) from err
    return {"facts_added": added}


HANDLERS = {TaskKind.PARSE_CV: handle_parse_cv}

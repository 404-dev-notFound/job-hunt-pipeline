"""RecordedProvider: replays saved model outputs through the real validation path (offline tests, golden
evals, and the JHP_ENV=test e2e run). It never touches the network and needs no key.

Recordings map "<prompt_name>:<sha256(untrusted_text)[:12]>" -> reply text; "<prompt_name>:*" is a fallback.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from contracts.ports import LLMRequest

from jhp.llm.catalog import Usage
from jhp.llm.errors import ProviderError
from jhp.llm.providers.base import BaseProvider, KeyHolder, Prepared, Reply, Repair

FALLBACK = "*"
RECORDED_TOKENS_IN = 1000
RECORDED_TOKENS_OUT = 100


def recording_key(prompt_name: str, untrusted_text: str) -> str:
    return f"{prompt_name}:{hashlib.sha256(untrusted_text.encode()).hexdigest()[:12]}"


class RecordedProvider(BaseProvider):
    id = "recorded"
    secret_name = None
    host = "recorded.invalid"

    def __init__(self, recordings: Mapping[str, str | list[str]], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._recordings = dict(recordings)
        self.requests: list[LLMRequest] = []

    @classmethod
    def from_file(cls, path: Path, **kwargs: Any) -> RecordedProvider:
        return cls(json.loads(path.read_text(encoding="utf-8")), **kwargs)

    async def _send(self, secret: KeyHolder | None, model: str, req: LLMRequest, prepared: Prepared,
                    schema: dict[str, Any], repair: Repair | None) -> Reply:
        self.requests.append(req)
        entry = self._recordings.get(recording_key(req.prompt_name, req.untrusted_text),
                                     self._recordings.get(f"{req.prompt_name}:{FALLBACK}"))
        if entry is None:
            raise ProviderError("bad_output", "no recording for this request")
        replies = [entry] if isinstance(entry, str) else entry
        text = replies[1] if repair is not None and len(replies) > 1 else replies[0]
        return Reply(text=text, usage=Usage(input_tokens=RECORDED_TOKENS_IN, output_tokens=RECORDED_TOKENS_OUT))

    async def _probe(self, secret: KeyHolder | None, model: str) -> list[str]:
        return sorted(set(self._models.values()))

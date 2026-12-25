"""A Gemini API that answers per model, rejects oversized schemas like the real one, and moves a fake clock."""
from __future__ import annotations

import asyncio
import json

import httpx
from contracts.models import Tier

from jhp.llm.providers.gemini import GeminiProvider
from tests.llm.helpers import CANARY_GEMINI, FakeSecrets, json_response

FLASH, LITE, SPARE = "gemini-3.8-flash", "gemini-3.1-flash-lite", "gemini-3.5-flash-lite"
MODELS = {Tier.TRIAGE: LITE, Tier.SCORE: LITE, Tier.TAILOR: FLASH}  # TAILOR: a user who chose the larger model
FACTS = {"facts": [{"kind": "skill", "data": [{"key": "skill", "value": "Python"}], "source_quote": "Python"}],
         "language": "en", "warnings": []}
USAGE = {"promptTokenCount": 2000, "candidatesTokenCount": 1000, "thoughtsTokenCount": 1000, "totalTokenCount": 4000}


def answer(body):
    return json_response({"candidates": [{"content": {"role": "model", "parts": [{"text": json.dumps(body)}]},
                                          "finishReason": "STOP", "index": 0}], "usageMetadata": USAGE}, lib=httpx)


def refuse(code, status):
    return json_response({"error": {"code": code, "status": status, "message": "provider text"}}, code, lib=httpx)


def keywords(node, inside_properties=False):
    if isinstance(node, list):
        return set().union(*(keywords(n) for n in node))
    if not isinstance(node, dict):
        return set()
    found = set() if inside_properties else set(node)
    return found.union(*(keywords(v, k == "properties" and not inside_properties) for k, v in node.items()))


class FakeGemini:
    """Answers per model, rejects a schema with counted arrays like the real API, and moves a fake clock."""

    def __init__(self, roll=0.5, **by_model):
        self.roll = roll
        self.now, self.sleeps, self.calls, self.bodies = 0.0, [], [], []
        self._answers = {FLASH: by_model.get("flash", []), LITE: by_model.get("lite", []), SPARE: by_model.get("spare", ["busy"])}
        self.transport = httpx.MockTransport(self._handle)

    def _handle(self, request):
        body = json.loads(request.content)
        model = str(request.url).split("/models/")[1].split(":")[0]
        limit = int(request.headers["X-Server-Timeout"])
        self.calls.append((model, limit))
        self.bodies.append(body)
        if "maxItems" in keywords(body["generationConfig"]["responseJsonSchema"]):
            return refuse(400, "INVALID_ARGUMENT")
        queue = self._answers[model]
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if item == "busy":
            item = BUSY
        if item == "deadline":  # the server gives up a few seconds before the limit we send it
            self.now += limit - 8
            return refuse(504, "DEADLINE_EXCEEDED")
        seconds, response = item
        self.now += seconds
        if isinstance(response, Exception):
            raise response
        return response

    async def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds

    def complete(self, req):
        provider = GeminiProvider(models=MODELS, secrets=FakeSecrets({"ai:gemini": CANARY_GEMINI}), transport=self.transport,
                                  sleep=self.sleep, rng=lambda: self.roll, clock=lambda: self.now)
        return asyncio.run(provider.complete(req))


BUSY = (1, refuse(503, "UNAVAILABLE"))

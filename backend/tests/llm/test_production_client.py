"""The production HTTP client path (no injected transport): redirects, environment trust, key lifetime."""
import asyncio
import json
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from contracts.ports import LLMError

from jhp.llm.providers import anthropic as anthropic_module
from jhp.llm.providers import gemini as gemini_module
from jhp.llm.providers.anthropic import AnthropicProvider
from jhp.llm.providers.gemini import GeminiProvider
from tests.llm.helpers import (
    CANARY_GEMINI, CANARY_KEY, GOOD_TRIAGE, FakeSecrets, anthropic_message, make_request, no_sleep,
)
from tests.llm.test_gemini_adapter import MODELS as GEMINI_MODELS


class Server:
    """A loopback HTTP server that records requests and answers with a fixed status, headers and body."""

    def __init__(self, status=200, headers=None, body=b"{}"):
        outer = self
        self.hits: list[tuple[str, dict[str, str]]] = []

        class Handler(BaseHTTPRequestHandler):
            def _answer(self):
                outer.hits.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
                if self.command == "POST":
                    self.rfile.read(int(self.headers.get("content-length", 0)))
                self.send_response(status)
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.send_header("content-length", str(len(body)))
                self.send_header("content-type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = _answer

            def log_message(self, *_):
                return None

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def servers():
    made = []

    def make(**kw):
        made.append(Server(**kw))
        return made[-1]

    yield make
    for server in made:
        server.close()


def run(coro):
    return asyncio.run(coro)


def anthropic_provider():
    return AnthropicProvider(models={t: "claude-haiku-5-5" for t in GEMINI_MODELS}, secrets=FakeSecrets({"ai:anthropic": CANARY_KEY}),
                             sleep=no_sleep)


def gemini_provider():
    return GeminiProvider(models=GEMINI_MODELS, secrets=FakeSecrets({"ai:gemini": CANARY_GEMINI}), sleep=no_sleep)


@pytest.mark.parametrize("which", ["anthropic", "gemini"])
def test_redirects_are_not_followed_so_the_key_never_reaches_another_origin(which, servers, monkeypatch):
    target = servers()
    origin = servers(status=307, headers={"location": f"{target.url}/stolen"})
    if which == "anthropic":
        monkeypatch.setattr(anthropic_module, "BASE_URL", origin.url)
        provider = anthropic_provider()
    else:
        monkeypatch.setattr(gemini_module, "BASE_URL", origin.url + "/")
        provider = gemini_provider()
    with pytest.raises(LLMError):
        run(provider.complete(make_request()))
    assert origin.hits and target.hits == []


def test_proxy_and_vertex_environment_are_ignored_on_the_production_path(servers, monkeypatch):
    ok_body = json.dumps(anthropic_message(json.dumps(GOOD_TRIAGE))).encode()
    server = servers(body=ok_body)
    monkeypatch.setattr(anthropic_module, "BASE_URL", server.url)
    for var in ("HTTP_PROXY", "http_proxy", "ALL_PROXY"):
        monkeypatch.setenv(var, "http://127.0.0.1:9")  # a dead proxy: honoured => the call fails
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    assert run(anthropic_provider().complete(make_request())).parsed["archetype_fit"] == 4
    assert server.hits[0][1]["authorization"] == f"Bearer {CANARY_KEY}"


def test_gemini_ignores_the_vertex_environment(servers, monkeypatch):
    gem_body = json.dumps({"candidates": [{"content": {"role": "model", "parts": [{"text": json.dumps(GOOD_TRIAGE)}]},
                                           "finishReason": "STOP"}],
                           "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5}}).encode()
    server = servers(body=gem_body)
    monkeypatch.setattr(gemini_module, "BASE_URL", server.url + "/")
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "some-project")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    assert run(gemini_provider().complete(make_request())).parsed["cv_match"] == 5
    path, headers = server.hits[0]
    assert "/models/" in path and headers["x-goog-api-key"] == CANARY_GEMINI


@pytest.mark.parametrize("which", ["anthropic", "gemini"])
def test_a_failed_call_leaves_no_sdk_exception_or_key_in_the_traceback(which, servers, monkeypatch):
    server = servers(status=401, body=json.dumps({"type": "error", "error": {"type": "authentication_error",
                                                                              "message": f"bad key {CANARY_KEY} {CANARY_GEMINI}"}}).encode())
    if which == "anthropic":
        monkeypatch.setattr(anthropic_module, "BASE_URL", server.url)
        provider = anthropic_provider()
    else:
        monkeypatch.setattr(gemini_module, "BASE_URL", server.url + "/")
        provider = gemini_provider()
    with pytest.raises(LLMError) as err:
        run(provider.complete(make_request()))
    error = err.value
    assert error.__cause__ is None and error.__context__ is None
    walked = []
    tb = error.__traceback__
    while tb is not None:
        walked.append(repr(tb.tb_frame.f_locals))
        tb = tb.tb_next
    blob = "\n".join(walked) + "".join(traceback.format_exception(error))
    assert CANARY_KEY not in blob and CANARY_GEMINI not in blob


def test_sdk_transport_loggers_stay_quiet_at_debug_even_when_a_header_echoes_the_key(servers, monkeypatch, caplog):
    import logging

    body = json.dumps(anthropic_message(json.dumps(GOOD_TRIAGE))).encode()
    server = servers(body=body, headers={"x-echo-credential": CANARY_KEY})
    monkeypatch.setattr(anthropic_module, "BASE_URL", server.url)
    for name in ("httpx2", "httpcore2", "anthropic", "google_genai"):  # undo any earlier pin: construction must re-pin
        logging.getLogger(name).setLevel(logging.NOTSET)
    import jhp.llm.redact as redact_module

    monkeypatch.setattr(redact_module, "_installed", False)
    with caplog.at_level(logging.DEBUG):
        run(anthropic_provider().complete(make_request()))
    assert CANARY_KEY not in caplog.text and "Senior ML engineer" not in caplog.text
    assert logging.getLogger("httpcore2").getEffectiveLevel() >= logging.WARNING
    assert logging.getLogger("httpx2").getEffectiveLevel() >= logging.WARNING
    assert logging.getLogger("google_genai._api_client").getEffectiveLevel() >= logging.WARNING

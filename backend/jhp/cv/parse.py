"""Parse an uploaded CV into unverified fact cards (task kind parse_cv, run by the worker).

The CV text comes from the render sidecar (PDF/DOCX) or from the user's own .tex (projected to plain text); it is
chunked to fit one LLM request, every returned quote is substring-checked against the FULL text, and the cards are
stored `unverified`. A .tex upload also yields deterministic `bullet` cards from its slots.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass

from contracts.llm_outputs import ParsedCv, ParsedFact
from contracts.models import FactCard
from contracts.ports import LLMError, LLMRouter, RenderClient
from pydantic import ValidationError

from jhp.cv import prompts
from jhp.cv.documents import BlobStore, DocumentStore
from jhp.cv.facts import FactStore, build_cards, bullet_cards
from jhp.cv.latex_policy import scan_tex
from jhp.cv.latex_text import latex_to_text
from jhp.cv.slots import parse_slots
from jhp.llm.errors import PROVIDER_REJECTED, QUOTA_EXHAUSTED, stored_code
from jhp.llm.pacing import limit_call_time

CHUNK_CHARS = 11000
MAX_CHUNKS = 8
PARSE_TOTAL_S = 270.0  # below the worker's 300 s task limit, which would hide the real error
MIN_CALL_S = 20.0
MAX_TEXT_CHARS = CHUNK_CHARS * MAX_CHUNKS


class ParseFailed(Exception):
    """parse_cv could not complete; `code` is the task error_code."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


def chunk_text(text: str, size: int = CHUNK_CHARS) -> list[str]:
    chunks, current = [], ""
    for line in text.splitlines(keepends=True):
        while len(line) > size:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:size])
            line = line[size:]
        if len(current) + len(line) > size:
            chunks.append(current)
            current = ""
        current += line
    if current.strip():
        chunks.append(current)
    return chunks


def is_tex(name: str) -> bool:
    return name.lower().endswith(".tex")


@dataclass
class CvParser:
    llm: LLMRouter
    render: RenderClient
    facts: FactStore
    docs: DocumentStore
    blobs: BlobStore

    def cv_text(self, name: str, data: bytes) -> str:
        if is_tex(name):
            violations = scan_tex(data)
            if violations:
                raise ParseFailed("forbidden_content", violations[0].message)
            return latex_to_text(data.decode("utf-8"))
        try:
            return self.render.extract(re.sub(r"[^a-z0-9_.-]", "_", name.lower())[:64] or "cv.pdf", data)
        except ValueError as exc:
            raise ParseFailed("bad_input", "unsupported file") from exc
        except Exception as exc:
            raise ParseFailed("extract_failed", "the CV text could not be extracted") from exc

    async def parse_document(self, document_id: int) -> int:
        """Store unverified cards for the uploaded document; returns how many were added."""
        ends = time.monotonic() + PARSE_TOTAL_S
        row = self.docs.get(document_id)
        if row is None:
            raise ParseFailed("not_found", "document not found")
        data = self.blobs.read(row.path)
        text = self.cv_text(row.file_name, data)
        if len(text.strip()) < 40:
            raise ParseFailed("empty_cv", "no readable text in the CV")
        if len(text) > MAX_TEXT_CHARS:
            raise ParseFailed("too_long", "the CV is too long to parse")
        parsed_facts: list[ParsedFact] = []
        failures = 0
        for chunk in chunk_text(text):
            try:
                left = ends - time.monotonic()
                if left < MIN_CALL_S:
                    raise ParseFailed("timeout", "the CV took too long to read")
                with limit_call_time(left):
                    result = await self.llm.complete(prompts.parse_request(chunk))
                parsed_facts.extend(ParsedCv.model_validate(result.parsed).facts)
            except ValidationError:
                failures += 1
            except LLMError as err:
                if stored_code(err) in (PROVIDER_REJECTED, QUOTA_EXHAUSTED):
                    raise ParseFailed(stored_code(err), str(err)) from err
                if err.code in {"invalid_key", "no_credit", "budget_stopped", "rate_limited", "network", "timeout", "overloaded"}:
                    raise ParseFailed(err.code, "the AI provider refused or failed") from err
                failures += 1
        if not parsed_facts:
            raise ParseFailed("bad_output", "the model returned no usable facts")
        start = len(self.facts.list())
        cards: list[FactCard] = build_cards(ParsedCv(facts=parsed_facts[:300]), text, document_id, start)
        if is_tex(row.file_name):
            smap = parse_slots(data.decode("utf-8"))
            cards += bullet_cards([(e.header, b.text) for e in smap.entries for b in e.bullets], text, document_id, start + len(cards))
        return len(self.facts.add_many(cards))

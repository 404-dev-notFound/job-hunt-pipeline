"""Scripted model replies for the end-to-end run. HARNESS ONLY: nothing in `jhp` imports this module.

`ScriptedProvider` is WP4's RecordedProvider with replies computed from the request instead of looked up: it goes
through the real prepare/validate/repair path (schema, verbatim checks happen in the callers), needs no key and
never touches the network. Replies are grounded in what the request carries, so the downstream gates see real data:
quotes are lines of the supplied posting or CV text, fact ids and texts come from the confirmed-facts block.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import contracts
from contracts.ports import LLMRequest

from jhp.llm.catalog import Usage
from jhp.llm.providers.base import KeyHolder, Prepared, Reply, Repair
from jhp.llm.recorded import RECORDED_TOKENS_IN, RECORDED_TOKENS_OUT, RecordedProvider

FIXTURES = Path(contracts.__file__).resolve().parent / "fixtures"
MIN_LINE = 12
MAX_CV_FACTS = 12
FACT_LINE = re.compile(r"^\[(\d+)\]\s+(.+)$", re.MULTILINE)


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def lines_of(text: str, limit: int) -> list[str]:
    """Non-trivial lines of a text, verbatim (stripped of surrounding space), in order."""
    found = [" ".join(line.split()) for line in text.splitlines()]
    return [line for line in found if len(line) >= MIN_LINE][:limit]


def confirmed_facts(req: LLMRequest) -> list[tuple[int, str]]:
    blocks = "\n".join(req.prefix_blocks)
    return [(int(match.group(1)), match.group(2).strip()) for match in FACT_LINE.finditer(blocks)]


def evaluation_for(req: LLMRequest) -> dict[str, Any]:
    """The contract's evaluation fixture with every quote replaced by a verbatim line of the posting."""
    out = fixture("evaluation")
    quote = (lines_of(req.untrusted_text, 1) or ["(empty posting)"])[0][:200]
    for dimension in out["dimensions"]:
        dimension["evidence"] = [{"quote": quote, "source": "jd"}]
    for requirement in out["requirements"]:
        requirement["jd_quote"], requirement["fact_ids"] = quote, []
    for gate in out["gates"].values():
        gate["quote"] = None
    for flag in out["risk_flags"]:
        flag["quote"] = None
    return out


def parsed_cv_for(req: LLMRequest) -> dict[str, Any]:
    facts = [{"kind": "bullet", "data": [{"key": "text", "value": line[:300]}], "source_quote": line[:300]}
             for line in lines_of(req.untrusted_text, MAX_CV_FACTS)]
    return {"facts": facts, "language": "en", "warnings": []}  # the parser refuses a CV too short to hold a line


def draft_for(prompt: str, req: LLMRequest) -> dict[str, Any]:
    facts = confirmed_facts(req)
    ids, text = [f[0] for f in facts[:1]], (facts[0][1] if facts else "Python and SQL experience.")
    if prompt == "answers":
        return {"answers": [{"question": "Why this role?", "answer": text, "fact_ids": ids}]}
    if prompt == "outreach":
        return {"subject": "A question about the role", "body": text, "fact_ids": ids}
    return {"paragraphs": [text], "fact_ids": ids}  # cover


def reply_for(req: LLMRequest) -> dict[str, Any]:
    name = req.prompt_name
    if name == "triage":
        return fixture("triage_output")
    if name == "evaluate":
        return evaluation_for(req)
    if name == "parse_cv":
        return parsed_cv_for(req)
    if name == "tailor":
        return {"summary": None, "entries": [], "skills": []}  # identity: the base CV renders unchanged
    if name == "propose_template":
        return fixture("proposed_template")
    return draft_for(name, req)


class ScriptedProvider(RecordedProvider):
    id = "scripted"

    def __init__(self, **kwargs: Any) -> None:
        super().__init__({}, **kwargs)

    async def _send(self, secret: KeyHolder | None, model: str, req: LLMRequest, prepared: Prepared,
                    schema: dict[str, Any], repair: Repair | None) -> Reply:
        self.requests.append(req)
        return Reply(text=json.dumps(reply_for(req)),
                     usage=Usage(input_tokens=RECORDED_TOKENS_IN, output_tokens=RECORDED_TOKENS_OUT))

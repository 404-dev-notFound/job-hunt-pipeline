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
SHEET_LINE = re.compile(r"^\[F(\d+)\]\s+\w+:\s*(.+)$", re.MULTILINE)  # `[F7] kind: text`: the fact sheets of jhp.drafts.sheet and jhp.scoring.factsheet
FACT_LINE = re.compile(r"^\[(\d+)\]\s+\w+:\s*(\{.*\})\s*$", re.MULTILINE)  # jhp.cv.facts.prompt_block: `[id] kind: {json}`


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def prose(line: str) -> bool:
    """A line a person wrote: several words, mostly letters, no LaTeX remnants (the CV text extractor keeps some)."""
    letters = sum(ch.isalpha() or ch == " " for ch in line)
    return len(line.split()) >= 6 and letters >= 0.85 * len(line) and not any(ch in line for ch in "\\{}[]*#&")


def lines_of(text: str, limit: int, only_prose: bool = False) -> list[str]:
    """Non-trivial lines or sentences of a text, verbatim substrings (the CV extractor can return one long line)."""
    found = [piece.strip() for piece in re.split(r"(?<=[.!?])\s+|\n", text)]
    return [line for line in found if len(line) >= MIN_LINE and (prose(line) or not only_prose)][:limit]


def confirmed_facts(req: LLMRequest) -> list[tuple[int, str]]:
    blocks = "\n".join(req.prefix_blocks)
    found = [(int(m.group(1)), m.group(2).strip()) for m in SHEET_LINE.finditer(blocks)]
    for match in FACT_LINE.finditer(blocks):
        data = json.loads(match.group(2))
        text = data.get("text") if isinstance(data.get("text"), str) else " ".join(str(v) for v in data.values())
        found.append((int(match.group(1)), text.strip()))
    return found


def posting_body(text: str) -> str:
    """The scorer puts a `Company/Role/Location` header (not part of the posting) before the posting text."""
    head, sep, body = text.partition("\n\n")
    return body if sep and head.startswith("Company:") else text


def evaluation_for(req: LLMRequest) -> dict[str, Any]:
    """The contract's evaluation fixture with every quote replaced by a verbatim line of the posting."""
    out = fixture("evaluation")
    quote = (lines_of(posting_body(req.untrusted_text), 1) or ["(empty posting)"])[0][:200]
    shown = next((m for m in SHEET_LINE.finditer("\n".join(req.prefix_blocks)) if len(m.group(2)) >= MIN_LINE), None)  # a confirmed fact, cited like an honest model does
    known = [{"quote": shown.group(2)[:200], "source": "profile"}] if shown else []
    ids = [int(shown.group(1))] if shown else []
    for dimension in out["dimensions"]:  # a strong match with verified evidence, so the job clears the user's threshold
        dimension["evidence"], dimension["evidence_level"], dimension["score_0_100"] = [{"quote": quote, "source": "jd"}, *known], "supported", 92
    out["gates"]["work_auth"] = {"verdict": "PASS", "note": "Right to work stated.", "quote": None}
    out["risk_flags"] = []
    for requirement in out["requirements"]:
        requirement["jd_quote"], requirement["fact_ids"] = quote, ids
    for strength in out["strengths"]:
        strength["fact_ids"] = ids
    for gate in out["gates"].values():
        gate["quote"] = None
    for flag in out["risk_flags"]:
        flag["quote"] = None
    return out


def parsed_cv_for(req: LLMRequest) -> dict[str, Any]:
    facts = [{"kind": "bullet", "data": [{"key": "text", "value": line[:300]}], "source_quote": line[:300]}
             for line in lines_of(req.untrusted_text, MAX_CV_FACTS, only_prose=True)]
    return {"facts": facts, "language": "en", "warnings": []}  # the parser refuses a CV too short to hold a line


ENTRY_LINE = re.compile(r"^entry (\S+):", re.MULTILINE)
BULLET_LINE = re.compile(r"^  (\S+)(?: \[fact \d+\])?: (.+)$", re.MULTILINE)


def tailor_for(req: LLMRequest) -> dict[str, Any]:
    """Reorder the bullets of the first CV entry with two or more of them (same words, each cited to the confirmed fact that holds them). That is
    the whole edit: the model never rewrites or invents. Without a matching entry it returns the identity edit."""
    slots = next((b for b in req.prefix_blocks if b.startswith("CV slots")), "")
    by_text = {text: fact_id for fact_id, text in confirmed_facts(req)}
    for entry in ENTRY_LINE.finditer(slots):
        after = slots[entry.end():]
        stop = ENTRY_LINE.search(after)
        bullets = [(m.group(1), m.group(2).strip()) for m in BULLET_LINE.finditer(after[: stop.start()] if stop else after)]
        cited = [{"slot_id": slot, "text": text, "fact_ids": [by_text[text]]} for slot, text in reversed(bullets) if text in by_text]
        if len(cited) == len(bullets) >= 2:
            return {"summary": None, "entries": [{"entry_id": entry.group(1), "bullets": cited, "dropped_slot_ids": []}], "skills": []}
    return {"summary": None, "entries": [], "skills": []}


def draft_for(prompt: str, req: LLMRequest) -> dict[str, Any]:
    facts = confirmed_facts(req)
    good = [f for f in facts if prose(f[1])]
    ids, text = [f[0] for f in good[:1]], (good[0][1] if good else "Python and SQL experience.")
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
        return tailor_for(req)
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

"""Prompt library: versioned Jinja templates, one per contract prompt, each carrying the shared
"Untrusted External Content" block. Templates render trusted text only (instructions, rubric); posting
text always travels in LLMRequest.untrusted_text and is wrapped by the provider layer.

Context values land in the system/prefix blocks, which the model treats as operator-trusted. Each prompt
therefore accepts only the keys in CONTEXT_PROVENANCE, and every one is data the user confirmed or owns:

- profile_summary: the user's own profile fields (targets, keywords, locations, visa) as saved by the wizard.
- facts_block: confirmed fact cards only (status "confirmed"), each line `[id] text` (drafts: `[F7] kind: text`); never raw CV text.
- slots_block: slot ids and current text of the user's own base CV (.tex).
- repair_rules: fixed sentences of this app (jhp/drafts/findings.py), chosen by check code; never model or posting text.
- rubric_version: a constant label.

Anything derived from a posting, a scraped page, an email, Apollo or any other third party (a recruiter's name or
title, a company blurb, a salary line) is untrusted and goes in `untrusted_text`, never in a context value.
Values are cleaned (invisible characters, wrapper tags) and size-capped before they are rendered.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, get_args

from contracts.llm_outputs import COVER_MAX_WORDS, OUTREACH_MAX_WORDS
from contracts.models import FactKind, FlagCode, Tier
from contracts.ports import PROMPT_OUTPUT_MODELS, LLMRequest
from jinja2 import FileSystemLoader, StrictUndefined
from jinja2.sandbox import SandboxedEnvironment

from jhp.llm.untrusted import sanitize_trusted

PROMPT_DIR = Path(__file__).with_name("prompts")
UNTRUSTED_PARTIAL = "_untrusted.j2"
VERSION_RE = re.compile(r"\{#\s*prompt_version:\s*([a-z_]+-v\d+)\s*#\}")
DEFAULT_RUBRIC_VERSION = "rubric-v1"
CONTEXT_PROVENANCE: dict[str, frozenset[str]] = {
    "triage": frozenset({"profile_summary"}),
    "evaluate": frozenset({"profile_summary", "rubric_version"}),
    "tailor": frozenset({"facts_block", "slots_block"}),
    "parse_cv": frozenset(),
    "propose_template": frozenset(),
    "answers": frozenset({"facts_block", "repair_rules"}),
    "outreach": frozenset({"facts_block", "repair_rules"}),
    "follow_up": frozenset({"facts_block", "repair_rules"}),
    "cover": frozenset({"facts_block", "repair_rules"}),
}
MAX_CONTEXT_CHARS = 20_000
RESERVED = frozenset({"flag_codes", "dimension_ids", "fact_kinds", "outreach_max_words", "cover_max_words",
                      "prompt_version"})


@dataclass(frozen=True)
class PromptSpec:
    tier: Tier
    max_output_tokens: int
    timeout_s: int = 60


# max_output_tokens is also what a request that got no answer is booked at (plus thinking), so it follows the real need: four
# answers of 100 words are about 800 tokens, a letter of 250 words about 400.
SPECS: dict[str, PromptSpec] = {
    "triage": PromptSpec(Tier.TRIAGE, 600),
    "evaluate": PromptSpec(Tier.SCORE, 3500, 120),
    "tailor": PromptSpec(Tier.TAILOR, 4000, 180),
    "parse_cv": PromptSpec(Tier.SCORE, 12000, 180),
    "propose_template": PromptSpec(Tier.SCORE, 1500, 90),
    "answers": PromptSpec(Tier.TAILOR, 1500, 120),
    "outreach": PromptSpec(Tier.TAILOR, 500, 90),
    "follow_up": PromptSpec(Tier.TAILOR, 500, 90),
    "cover": PromptSpec(Tier.TAILOR, 900, 90),
}


@dataclass(frozen=True)
class RenderedPrompt:
    name: str
    version: str
    system: str
    prefix_blocks: tuple[str, ...]


def _dimension_ids() -> list[str]:
    from contracts.models import DimensionId

    return list(get_args(DimensionId))


class PromptLibrary:
    def __init__(self, directory: Path = PROMPT_DIR) -> None:
        self._dir = directory
        self._env = SandboxedEnvironment(loader=FileSystemLoader(str(directory)), undefined=_Undefined,
                                         keep_trailing_newline=False, trim_blocks=True, lstrip_blocks=True)
        self._env.globals.update(
            flag_codes=list(get_args(FlagCode)), dimension_ids=_dimension_ids(), fact_kinds=list(get_args(FactKind)),
            outreach_max_words=OUTREACH_MAX_WORDS, cover_max_words=COVER_MAX_WORDS,
        )

    def names(self) -> list[str]:
        return sorted(p.stem for p in self._dir.glob("*.j2") if not p.name.startswith("_"))

    def version(self, name: str) -> str:
        match = VERSION_RE.search(self._source(name))
        if match is None:
            raise ValueError(f"prompt {name!r} has no prompt_version header")
        return match.group(1)

    def render(self, name: str, **context: Any) -> RenderedPrompt:
        if name not in PROMPT_OUTPUT_MODELS:
            raise ValueError(f"unknown prompt {name!r}")
        clash = RESERVED & context.keys() - {"prompt_version"}
        if clash:
            raise ValueError(f"reserved template variables: {sorted(clash)}")
        unknown = context.keys() - CONTEXT_PROVENANCE[name] - {"prompt_version"}
        if unknown:
            raise ValueError(f"prompt {name!r} does not accept context {sorted(unknown)}: untrusted data belongs in untrusted_text")
        version = self.version(name)
        template = self._env.get_template(f"{name}.j2")
        clean = {k: _clean_value(k, v) for k, v in context.items()}
        ctx = template.new_context({"rubric_version": DEFAULT_RUBRIC_VERSION, **clean, "prompt_version": version})
        system = "".join(template.blocks["system"](ctx)).strip()
        rubric = "".join(template.blocks["rubric"](ctx)).strip() if "rubric" in template.blocks else ""
        return RenderedPrompt(name, version, system, (rubric,) if rubric else ())

    def build_request(self, name: str, *, untrusted_text: str, run_step_id: int | None = None,
                      tier: Tier | None = None,
                      context: Mapping[str, Any] | None = None) -> LLMRequest:
        rendered = self.render(name, **dict(context or {}))
        spec = SPECS[name]
        return LLMRequest(tier=tier or spec.tier, prompt_name=name, prompt_version=rendered.version,
                          system=rendered.system, prefix_blocks=list(rendered.prefix_blocks), untrusted_text=untrusted_text,
                          output_model=PROMPT_OUTPUT_MODELS[name], max_output_tokens=spec.max_output_tokens,
                          timeout_s=spec.timeout_s, run_step_id=run_step_id)

    def _source(self, name: str) -> str:
        path = self._dir / f"{name}.j2"
        if not path.is_file() or "/" in name or "\\" in name:
            raise ValueError(f"unknown prompt {name!r}")
        return path.read_text(encoding="utf-8")


class _Undefined(StrictUndefined):
    """Optional variables render as empty; anything else about them (attributes, calls) still fails loudly."""

    def __bool__(self) -> bool:
        return False

    def __str__(self) -> str:
        return ""

    def __iter__(self):
        return iter(())


def _clean_value(key: str, value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError(f"context value {key!r} must be a string")
    if len(value) > MAX_CONTEXT_CHARS:
        raise ValueError(f"context value {key!r} is longer than {MAX_CONTEXT_CHARS} characters")
    return sanitize_trusted(value)

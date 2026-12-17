"""Prompt library: versioned Jinja templates, one per contract prompt, each carrying the shared
"Untrusted External Content" block. Templates render trusted text only (instructions, rubric); posting
text always travels in LLMRequest.untrusted_text and is wrapped by the provider layer.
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

PROMPT_DIR = Path(__file__).with_name("prompts")
UNTRUSTED_PARTIAL = "_untrusted.j2"
VERSION_RE = re.compile(r"\{#\s*prompt_version:\s*([a-z_]+-v\d+)\s*#\}")
DEFAULT_RUBRIC_VERSION = "rubric-v1"
MAX_PREFIX_BLOCKS = 4
RESERVED = frozenset({"flag_codes", "dimension_ids", "fact_kinds", "outreach_max_words", "cover_max_words",
                      "prompt_version"})


@dataclass(frozen=True)
class PromptSpec:
    tier: Tier
    max_output_tokens: int
    timeout_s: int = 60


SPECS: dict[str, PromptSpec] = {
    "triage": PromptSpec(Tier.TRIAGE, 600),
    "evaluate": PromptSpec(Tier.SCORE, 3500, 120),
    "tailor": PromptSpec(Tier.TAILOR, 4000, 180),
    "parse_cv": PromptSpec(Tier.SCORE, 12000, 180),
    "propose_template": PromptSpec(Tier.SCORE, 1500, 90),
    "answers": PromptSpec(Tier.SCORE, 3000, 120),
    "outreach": PromptSpec(Tier.SCORE, 700, 60),
    "cover": PromptSpec(Tier.TAILOR, 1200, 90),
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
        version = self.version(name)
        template = self._env.get_template(f"{name}.j2")
        ctx = template.new_context({"rubric_version": DEFAULT_RUBRIC_VERSION, **context, "prompt_version": version})
        system = "".join(template.blocks["system"](ctx)).strip()
        rubric = "".join(template.blocks["rubric"](ctx)).strip() if "rubric" in template.blocks else ""
        return RenderedPrompt(name, version, system, (rubric,) if rubric else ())

    def build_request(self, name: str, *, untrusted_text: str, extra_prefix_blocks: tuple[str, ...] = (),
                      run_step_id: int | None = None, tier: Tier | None = None,
                      context: Mapping[str, Any] | None = None) -> LLMRequest:
        rendered = self.render(name, **dict(context or {}))
        spec = SPECS[name]
        blocks = [*rendered.prefix_blocks, *extra_prefix_blocks]
        if len(blocks) > MAX_PREFIX_BLOCKS:
            raise ValueError(f"at most {MAX_PREFIX_BLOCKS} prefix blocks are supported")
        return LLMRequest(tier=tier or spec.tier, prompt_name=name, prompt_version=rendered.version,
                          system=rendered.system, prefix_blocks=blocks, untrusted_text=untrusted_text,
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

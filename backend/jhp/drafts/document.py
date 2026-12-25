"""The markdown of answers.md: the answers, then a fact-check part that is for the user and never copied into a form."""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from contracts.models import FactCard, GuardCheck

from jhp.drafts.findings import reasons
from jhp.drafts.sheet import fact_line

CHECK_HEADING = "# Fact check (for you, not for the form)"
MAX_FACT_CHARS = 90
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def plain(text: str) -> str:
    """Single-line plain text for markdown output: no control characters, no markup-significant line starts."""
    return " ".join(_CONTROL.sub(" ", text).split())


@dataclass(frozen=True)
class JudgedAnswer:
    question: str
    answer: str
    fact_ids: tuple[int, ...]
    checks: tuple[GuardCheck, ...] = field(default=())
    question_ok: bool = True

    @property
    def passed(self) -> bool:
        return not any(c.severity == "block" for c in self.checks)


def without_checks(answers_md: str) -> str:
    """Only what may be copied into a form (the launch pack makes copy boxes from it)."""
    return answers_md.split(f"\n{CHECK_HEADING}", 1)[0]


def _fact(card: FactCard | None, fact_id: int) -> str:
    text = plain(fact_line(card)) if card else ""
    return f"  - F{fact_id}: {text[:MAX_FACT_CHARS]}{'...' if len(text) > MAX_FACT_CHARS else ''}"


def answers_markdown(role: str, company: str, answers: Sequence[JudgedAnswer], facts: dict[int, FactCard]) -> str:
    written = [a for a in answers if a.passed]
    parts = [f"# Answers for {plain(role)} at {plain(company)}"]
    parts += [f"## {plain(a.question)}\n\n{plain(a.answer)}" for a in written]
    notes = [CHECK_HEADING, ""]
    for number, item in enumerate(written, start=1):
        notes += [f"- Answer {number} rests on:", *(_fact(facts.get(i), i) for i in dict.fromkeys(item.fact_ids))]
    for item in answers:
        if not item.passed:
            question = f'"{plain(item.question)}"' if item.question_ok else "a question that did not pass the safety check"
            notes.append(f"- Not drafted: {question}. Reason: {reasons(item.checks)}.")
    return "\n\n".join([*parts, "\n".join(notes)]) + "\n"

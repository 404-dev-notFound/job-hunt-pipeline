"""What a blocked draft is told (rules for the repair turn) and what the user reads (why an answer was not drafted).

Both are fixed sentences chosen by the check's code. The check's own message can hold the model's words, so it travels to the
model as untrusted data only and never into a draft file.
"""
from __future__ import annotations

from collections.abc import Iterable

from contracts.models import GuardCheck

_INVENTED_NUMBER = ("Leave out every number the fact sheet does not hold, or copy it exactly.", "a number is not in your facts")
_MARKUP = ("Plain text only: no brackets, tags, links or placeholders.", "it held a link, markup or a placeholder")
RULES: dict[str, tuple[str, str]] = {
    "scope_inflation": ("Use the verb of the fact itself, never a stronger one. A fact without such a verb: \"I worked on\" or \"My research covered\".",
                        "it claimed more ownership than your facts"),
    "delegated_authorship": ("Say that the work was done by others, as the fact does.", "it claimed work your facts say others did"),
    "invented_metric": _INVENTED_NUMBER,
    "invented_date": _INVENTED_NUMBER,
    "invented_employer": ("Remove every name that is not in the fact sheet.", "it named something that is not in your facts"),
    "invented_title": ("Remove every job title that is not in the fact sheet.", "it named a job title that is not in your facts"),
    "invented_skill": ("Remove every tool or skill that is not in the fact sheet, or spell it as the sheet does.",
                       "it named a skill or tool that is not in your facts"),
    "no_fact_cited": ("Use at least one fact and put its id in fact_ids.", "it cited none of your facts"),
    "unconfirmed_fact": ("Cite only ids of the fact sheet.", "it cited a fact you have not confirmed"),
    "dash_character": ("Use commas or full stops instead of dashes.", "it used characters a draft may not hold"),
    "forbidden_phrase": ("Remove the cliche.", "it used a cliche from the blocked list"),
    "markup_in_draft": _MARKUP,
    "link_in_draft": _MARKUP,
}
_OTHER = ("Write plain sentences only.", "it did not pass the safety check")


def _blocking(checks: Iterable[GuardCheck]) -> list[str]:
    return list(dict.fromkeys(c.code for c in checks if c.severity == "block"))


def repair_rules(checks: Iterable[GuardCheck]) -> str:
    return "\n".join(f"- {rule}" for rule in dict.fromkeys(RULES.get(code, _OTHER)[0] for code in _blocking(checks)))


def reasons(checks: Iterable[GuardCheck]) -> str:
    return "; ".join(dict.fromkeys(RULES.get(code, _OTHER)[1] for code in _blocking(checks)))


def as_data(checks: Iterable[GuardCheck]) -> str:
    return "\n".join(f"Finding: {c.message}" for c in checks if c.severity == "block")

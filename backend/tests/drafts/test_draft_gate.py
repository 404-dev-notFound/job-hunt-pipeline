"""The fact gate on draft wording: true sentences pass, invented or inflated ones do not.

Every "passes" case failed before with the real Gemini run of 2026-12-25 (same shape, fictional facts).
"""
import pytest

from jhp.cv import claims as cl
from jhp.cv.fact_gate import Grounding, check_text

FACTS = "\n".join([
    "Built a 412K-parameter CNN on 30 years of weather data.",
    "Designed, as sole engineer, a permit-driven routing engine (greedy matching) that assigns 90,000+ parcels to the right depot, "
    "replacing a manual process.",
    "Took a document pipeline (FastAPI, Kafka) to production for 3 depots.",
    "Contributed fixes to the open-source tracing library.",
    "Contributed, with two others, a billing dashboard for the finance team.",
    "Engineered a queue monitor in Python.",
])
POSTING = "Globex Labs is hiring. You will join the Autonomous Systems group. Requirements: Rust, Kubernetes, 5 years of experience."


def codes(text, *, posting=POSTING):
    ground = Grounding(FACTS, entity_phrases=("Acme Robotics", "Data Engineer"), posting_text=posting, allow_posting_numbers=True)
    return {c.code for c in check_text(text, ground) if c.severity == "block"}


@pytest.mark.parametrize("text", [
    "For a climate study I built a 412K-parameter CNN.",  # was: invented_employer 'k-parameter'
    "I designed a permit-driven routing engine that assigns 90,000+ parcels.",  # was: scope_inflation, the verb stood alone
    "I built a queue monitor in Python.",  # 'engineered' is as strong as 'built'
    "I engineered a queue monitor in Python.",
    "I have designed a permit-driven routing engine.",
    "I took a document pipeline to production.",
    "I contributed fixes to the open-source tracing library.",
    "For the depots I took a Kafka-based document pipeline to production.",
    "The role asks for Rust, which my work so far does not cover.",
    "The role asks for Rust and Kubernetes. I took a document pipeline to production.",
    "The posting mentions the Autonomous Systems group.",
])
def test_a_true_sentence_passes(text):
    assert codes(text) == set()


@pytest.mark.parametrize(("text", "code"), [
    # invented names, also when they hide behind a number or a hyphen
    ("For a climate study I built a 500K-parameter CNN.", "invented_metric"),
    ("I built a 412K-parameter CNN at Initech.", "invented_employer"),
    ("I built a CNN at K-Initech.", "invented_employer"),
    ("I took an Initech-powered document pipeline to production.", "invented_employer"),
    ("I took a document pipeline to production at Initech-Kafka.", "invented_employer"),
    ("I built a CNN at 3-Initech.", "invented_employer"),
    ("I built a CNN at 3Initech.", "invented_skill"),
    # a name from the posting is not a past employer or a skill of the candidate
    ("I built a CNN at Globex Labs.", "invented_employer"),
    ("I took a document pipeline to production in the Autonomous Systems group.", "invented_employer"),
    ("The role asks for Rust, and I know Rust well.", "invented_skill"),
    ("I know the Rust the role asks for.", "invented_skill"),
    ("The role asks for Rust, used daily at Globex Labs.", "invented_employer"),
    ("The role asks for Rust, used at Globex Labs.", "invented_employer"),
    ("The role asks for Rust and I used Kubernetes.", "invented_skill"),
    ("I know Rust. The role asks for Kubernetes and Rust.", "invented_skill"),
    ("The role asks for Terraform.", "invented_skill"),  # not in the posting either
    ("I have 5 years of experience.", "invented_metric"),
    # ownership stays at the level of the fact
    ("I built an end-to-end document pipeline.", "scope_inflation"),
    ("I have built an end-to-end document pipeline.", "scope_inflation"),
    ("I've also engineered a document pipeline.", "scope_inflation"),
    ("I built the open-source tracing library.", "scope_inflation"),
    ("I designed a billing dashboard for the finance team.", "scope_inflation"),
    ("I led the permit-driven routing engine.", "scope_inflation"),
])
def test_an_invented_or_inflated_sentence_is_blocked(text, code):
    assert code in codes(text)


def test_posting_terms_need_the_drafts_switch():
    """CV slots never set it: there nothing from the posting may be named."""
    ground = Grounding(FACTS, posting_text=POSTING)
    assert "invented_skill" in {c.code for c in check_text("The role asks for Rust.", ground)}


def test_a_verb_that_stands_alone_reaches_its_object_but_not_the_next_statement():
    source = "Designed, as sole engineer, a routing engine, supported the release, the billing dashboard."
    assert cl.scope_inflations("I designed a routing engine.", [source]) == []
    assert cl.scope_inflations("I designed the billing dashboard.", [source]) != []


def test_experience_nouns_are_not_verbs():
    assert cl.opening_tier("I have design experience") is None and cl.opening_tier("I have built a tool") == ("built", 2)

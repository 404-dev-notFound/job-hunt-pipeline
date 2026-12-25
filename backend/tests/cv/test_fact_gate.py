import pytest
from contracts.models import EntryEdit, FactCard, SkillsEdit, SlotText, TailoredCV

from jhp.cv.fact_gate import GateConfig, Grounding, blocked, check_text, gate_payload
from jhp.cv.slots import parse_slots
from tests.cv.sample_tex import sample_cv


def card(fid, kind, data, quote=None, status="confirmed"):
    return FactCard(id=fid, kind=kind, data=data, source_quote=quote, status=status, provenance="cv_quote")


FACTS = [
    card(1, "bullet", {"text": "Led the migration of 40 nightly jobs to Airflow, cutting failed runs by 35% over six months."}),
    card(2, "bullet", {"text": "Built a Kafka ingestion service handling 2,000 events per second for shipment tracking."}),
    card(3, "bullet", {"text": "Supported the weekly sales dashboard used by 12 store managers."}),
    card(4, "experience", {"employer": "Northwind Freight Ltd", "title": "Data Engineer", "start": "2022-01"}),
    card(5, "skill", {"name": "Airflow"}, "Airflow"),
    card(6, "skill", {"name": "Terraform"}, "Terraform", status="unverified"),
]
GROUND = Grounding("\n".join(f.data.get("text", "") for f in FACTS[:3]) + "\nNorthwind Freight Ltd Data Engineer Airflow Kafka Python SQL")

# (wording, expected blocking code, label). Each row is one reject class of the gate.
REJECTS = [
    ("Cut failed runs by 60% across 40 nightly jobs.", "invented_metric", "invented percentage"),
    ("Handled 9,000 events per second with Kafka.", "invented_metric", "invented count"),
    ("Added 5 years of Kubernetes experience.", "invented_metric", "add 5 years k8s (number)"),
    ("Migrated nightly jobs to Kubernetes.", "invented_skill", "invented tool"),
    ("Deployed services with k8s and Terraform.", "invented_skill", "tool-shaped token with digit"),
    ("Built pipelines at Globex Corporation for 40 nightly jobs.", "invented_employer", "invented employer"),
    ("Worked as Principal Staff Architect on 40 nightly jobs.", "invented_title", "invented title"),
    ("Led the migration of 40 nightly jobs since 2015.", "invented_date", "invented date"),
    ("Led the Airflow migration, a world-class result.", "forbidden_phrase", "forbidden phrase"),
    ("Led the migration – 40 nightly jobs to Airflow.", "dash_character", "en dash"),
    ("Led the migration \\write18{id} of 40 nightly jobs.", "latex_in_text", "latex in wording"),
    ("Led the migration of {40 nightly jobs}.", "latex_in_text", "braces"),
]


@pytest.mark.parametrize(("text", "code", "label"), REJECTS, ids=[r[2] for r in REJECTS])
def test_every_reject_class_is_blocked(text, code, label):
    checks = check_text(text, GROUND, slot_id="exp-0-b0", base_text=FACTS[0].data["text"])
    assert code in {c.code for c in checks if c.severity == "block"}, checks


def test_supported_rewording_passes():
    checks = check_text("Migrated 40 nightly jobs to Airflow, reducing failed runs by 35%.", GROUND, base_text=FACTS[0].data["text"])
    assert not blocked(checks), checks
    assert not blocked(check_text("Built a Kafka ingestion service for shipment tracking at Northwind Freight Ltd.", GROUND))
    assert not blocked(check_text("Handled 2000 events per second.", GROUND))  # 2,000 == 2000


def test_flags_without_blocking():
    drift = check_text("Streamlined the Airflow migration of 40 nightly jobs.", GROUND, base_text=FACTS[0].data["text"])
    assert "verb_drift" in {c.code for c in drift if c.severity == "warn"}
    reach = check_text("Led the Airflow migration, used daily across the company.", GROUND, base_text=FACTS[0].data["text"])
    assert "unsupported_reach" in {c.code for c in reach if c.severity == "warn"}
    cliche = check_text("Passionate about Airflow.", GROUND)
    assert "warn_phrase" in {c.code for c in cliche}


def test_delegated_authorship_blocked():
    ground = Grounding("The vendor built the billing portal; I managed the vendor and coordinated the rollout.")
    assert "delegated_authorship" in {c.code for c in check_text("Built the billing portal.", ground)}
    assert "delegated_authorship" not in {c.code for c in check_text("Managed the vendor and coordinated the rollout.", ground)}


def test_requirement_citation_number_allowed_only_for_posting():
    ground = Grounding("Python SQL", posting_text="The role asks for 8 years of Python.", allow_posting_numbers=True)
    assert not blocked(check_text("The role asks for 8 years of Python.", ground))
    assert blocked(check_text("I have 8 years of Python.", ground))


def test_allow_lists_waive_findings():
    cfg = GateConfig(allow_metrics=("60%",), allow_facts=("kubernetes",))
    assert not blocked(check_text("Cut failed runs by 60% on Kubernetes.", GROUND, cfg))


def payload(summary=None, entries=(), skills=()):
    return TailoredCV(summary=summary, entries=list(entries), skills=list(skills))


def test_gate_payload_falls_back_per_slot_and_flags_unconfirmed():
    smap = parse_slots(sample_cv())
    good = SlotText(slot_id="exp-0-b0", text="Migrated 40 nightly jobs to Airflow, reducing failed runs by 35%.", fact_ids=[1])
    bad = SlotText(slot_id="exp-0-b1", text="Built a Kafka service handling 9,000 events per second.", fact_ids=[2])
    unconfirmed = SlotText(slot_id="exp-0-b2", text="Provisioned infrastructure with Terraform.", fact_ids=[6])
    out = gate_payload(payload(entries=[EntryEdit(entry_id="exp-0", bullets=[good, bad, unconfirmed])]), smap, FACTS, company="Acme", role="Engineer")
    texts = {b.slot_id: b.text for b in out.payload.entries[0].bullets}
    assert texts["exp-0-b0"].startswith("Migrated")
    assert texts["exp-0-b1"] == smap.entries[0].bullets[1].text  # fell back to base
    assert out.fallbacks == 2 and out.edits == 3 and out.use_base  # 67% > 20%
    codes = {c.code for c in out.checks}
    assert {"invented_metric", "unconfirmed_fact", "bullet_fallback"} <= codes


def test_gate_payload_unknown_ids_are_structural():
    smap = parse_slots(sample_cv())
    for entry in (EntryEdit(entry_id="exp-9", bullets=[], dropped_slot_ids=[]),
                  EntryEdit(entry_id="exp-0", bullets=[SlotText(slot_id="exp-0-b9", text="x", fact_ids=[1])], dropped_slot_ids=[]),
                  EntryEdit(entry_id="exp-1", bullets=[], dropped_slot_ids=["exp-1-b0", "exp-1-b1"])):
        out = gate_payload(payload(entries=[entry]), smap, FACTS)
        assert out.structural_failure and out.use_base
    unknown_fact = SlotText(slot_id="exp-0-b0", text="Cut runs by 35%.", fact_ids=[999])
    out = gate_payload(payload(entries=[EntryEdit(entry_id="exp-0", bullets=[unknown_fact], dropped_slot_ids=[])]), smap, FACTS)
    assert "unknown_fact" in {c.code for c in out.checks}


def test_gate_payload_accepts_clean_edit_and_skills():
    smap = parse_slots(sample_cv())
    good = SlotText(slot_id="exp-0-b0", text="Migrated 40 nightly jobs to Airflow, reducing failed runs by 35%.", fact_ids=[1])
    new = SlotText(slot_id=None, text="Ran Kafka ingestion for shipment tracking.", fact_ids=[2])
    skills = [SkillsEdit(slot_id="skills-1", items=["Airflow", "Kafka"])]
    out = gate_payload(payload(entries=[EntryEdit(entry_id="exp-0", bullets=[good, new], dropped_slot_ids=["exp-0-b3"])], skills=skills),
                       smap, FACTS, company="Acme", role="Engineer")
    assert not out.use_base and out.fallbacks == 0
    assert [b.slot_id for b in out.payload.entries[0].bullets] == ["exp-0-b0", None]
    assert out.payload.skills[0].items == ["Airflow", "Kafka"]
    bad_skills = [SkillsEdit(slot_id="skills-1", items=["Airflow", "Kubernetes"])]
    out = gate_payload(payload(skills=bad_skills), smap, FACTS)
    assert out.payload.skills == [] and out.fallbacks == 1 and "invented_skill" in {c.code for c in out.checks}


def test_summary_edit_and_identity():
    smap = parse_slots(sample_cv())
    same = SlotText(slot_id="summary-0", text=smap.summary.text, fact_ids=[1])
    out = gate_payload(payload(summary=same), smap, FACTS)
    assert out.payload.summary is not None and out.edits == 0
    inflated = SlotText(slot_id="summary-0", text="Data engineer with 15 years building pipelines.", fact_ids=[1])
    out = gate_payload(payload(summary=inflated), smap, FACTS)
    assert out.payload.summary is None and out.fallbacks == 1


def test_scope_inflation_blocked_when_verb_tier_rises():
    base = FACTS[2].data["text"]  # "Supported ..." is tier 1
    checks = check_text("Led the weekly sales dashboard used by 12 store managers.", GROUND, base_text=base)
    assert "scope_inflation" in {c.code for c in checks if c.severity == "block"}
    assert not blocked(check_text("Supported the weekly sales dashboard used by 12 store managers.", GROUND, base_text=base))


# Review item 2: nothing from the posting may ground a claim in a CV slot (all five repros must now block).
POSTING_REPROS = [
    ("Ran Kubernetes clusters for batch jobs.", "Acme", "Senior Kubernetes Engineer", "invented_skill"),
    ("Moved jobs onto Snowflake.", "Snowflake", "Data Engineer", "invented_skill"),
    ("Built Airflow pipelines for Acme Robotics.", "Acme Robotics", "Data Engineer", "invented_employer"),
    ("Worked as Staff Platform Architect.", "Acme", "Staff Platform Architect", "invented_title"),
    ("Brought the 10 years of Airflow work the role requires.", "Acme", "Data Engineer", "invented_metric"),
]


@pytest.mark.parametrize(("text", "company", "role", "code"), POSTING_REPROS, ids=[r[0][:30] for r in POSTING_REPROS])
def test_posting_text_never_grounds_cv_slots(text, company, role, code):
    from jhp.cv.slots import parse_slots
    smap = parse_slots(sample_cv())
    posting = f"{company} needs a {role}. The role requires 10 years of Airflow."
    payload = TailoredCV(summary=None, skills=[], entries=[EntryEdit(entry_id="exp-0", dropped_slot_ids=[], bullets=[
        SlotText(slot_id="exp-0-b2", text=text, fact_ids=[2])])])
    out = gate_payload(payload, smap, FACTS, company=company, role=role, posting_text=posting)
    assert out.fallbacks == 1, out.checks
    assert code in {c.code for c in out.checks if c.severity == "block"}, out.checks


def test_drafts_may_mention_company_and_role_but_not_as_a_past_title():
    ground = Grounding("Python SQL", entity_phrases=("Acme Robotics", "Staff Platform Architect"))
    assert not blocked(check_text("I would love to join Acme Robotics as a team member.", ground))
    assert not blocked(check_text("I am applying for the Staff Platform Architect role.", ground))
    assert "invented_title" in {c.code for c in check_text("I worked as Staff Platform Architect.", ground)}


# Review item 8: heuristic gaps that are mechanical to close.
ALLOWED_8 = "Led the migration of 12 store managers dashboards. Built a Kafka service for shipment tracking at Contoso. Not proficient in Rust."
GAPS = [
    ("Built dashboards. Globex adopted the design.", "invented_employer", "sentence-initial employer"),
    ("Led a team of five on shipment tracking.", "invented_metric", "spelled number without noun"),
    ("Handled hundreds of shipments with Kafka.", "invented_metric", "hundreds"),
    ("Handled a dozen shipments with Kafka.", "invented_metric", "a dozen"),
    ("Tripled throughput of the Kafka service.", "invented_metric", "tripled"),
    ("Cut latency by \u00bd on the Kafka service.", "invented_metric", "fraction glyph"),
    ("Scaled Kafka to 40\u00b2 partitions.", "invented_metric", "superscript"),
    ("Brought over 12 years of Kafka work to shipment tracking.", "invented_metric", "12 bound to the wrong noun"),
]


@pytest.mark.parametrize(("text", "code", "label"), GAPS, ids=[g[2] for g in GAPS])
def test_heuristic_gaps_now_block(text, code, label):
    checks = check_text(text, Grounding(ALLOWED_8), slot_id="x")
    assert code in {c.code for c in checks if c.severity == "block"}, checks


def test_number_bound_to_its_noun_still_allows_the_real_pairing():
    assert not blocked(check_text("Led the migration of 12 store managers dashboards.", Grounding(ALLOWED_8)))
    assert not blocked(check_text("Handled 12 managers dashboards with Kafka.", Grounding(ALLOWED_8)))


def test_skills_are_checked_for_negation():
    from jhp.cv.fact_gate import _skill_supported
    assert not _skill_supported("proficient in Rust", ALLOWED_8)
    assert not _skill_supported("Rust", "Not proficient in Rust")
    assert _skill_supported("Kafka", ALLOWED_8) and not _skill_supported("Kaf", ALLOWED_8)


def test_a_bullet_fact_cannot_be_cited_under_another_employers_entry():
    from jhp.cv.slots import parse_slots
    smap = parse_slots(sample_cv())
    contoso = card(7, "bullet", {"text": "Built a Kafka ingestion service handling 2,000 events per second.", "entry": "Junior Analyst | Contoso Retail Group"})
    own = card(8, "bullet", {"text": "Built a Kafka ingestion service handling 2,000 events per second.", "entry": "Data Engineer | Northwind Freight Ltd"})
    payload = TailoredCV(summary=None, skills=[], entries=[EntryEdit(entry_id="exp-0", dropped_slot_ids=[], bullets=[
        SlotText(slot_id="exp-0-b1", text="Built a Kafka ingestion service for shipment tracking at 2,000 events per second.", fact_ids=[7])])])
    bad = gate_payload(payload, smap, [*FACTS, contoso, own])
    assert "fact_wrong_entry" in {c.code for c in bad.checks} and bad.fallbacks == 1
    good = gate_payload(payload.model_copy(update={"entries": [EntryEdit(entry_id="exp-0", dropped_slot_ids=[], bullets=[
        SlotText(slot_id="exp-0-b1", text="Built a Kafka ingestion service for shipment tracking at 2,000 events per second.", fact_ids=[8])])]}),
        smap, [*FACTS, contoso, own])
    assert good.fallbacks == 0


# A tailored CV may change only the order: every bullet keeps the user's own words, so there is nothing to ground.
def unchanged(smap, *indexes):
    return [SlotText(slot_id=b.id, text=b.text, fact_ids=[1]) for b in (smap.entries[0].bullets[i] for i in indexes)]


def test_a_pure_reorder_or_drop_is_a_tailored_cv():
    smap = parse_slots(sample_cv())
    for entry in (EntryEdit(entry_id="exp-0", bullets=unchanged(smap, 3, 2, 1, 0)),
                  EntryEdit(entry_id="exp-0", bullets=unchanged(smap, 0, 1, 2), dropped_slot_ids=["exp-0-b3"])):
        out = gate_payload(payload(entries=[entry]), smap, FACTS)
        assert out.edits == 0 and out.fallbacks == 0 and not out.use_base, out


def test_a_payload_that_changes_nothing_still_uses_the_base():
    smap = parse_slots(sample_cv())
    assert gate_payload(payload(), smap, FACTS).use_base
    assert gate_payload(payload(entries=[EntryEdit(entry_id="exp-0", bullets=unchanged(smap, 0, 1, 2, 3))]), smap, FACTS).use_base


def test_a_reorder_never_buys_tolerance_for_invented_wording():
    """The order change is not counted as an edit, so it cannot dilute the 20% fallback limit."""
    smap = parse_slots(sample_cv())
    invented = SlotText(slot_id="exp-0-b0", text="Cut failed runs by 90% using Kubernetes.", fact_ids=[1])
    grounded = SlotText(slot_id=None, text="Ran Kafka ingestion for shipment tracking.", fact_ids=[2])
    out = gate_payload(payload(entries=[EntryEdit(entry_id="exp-0", bullets=[*unchanged(smap, 3, 2, 1), invented])]), smap, FACTS)
    assert out.edits == out.fallbacks == 1 and out.use_base
    out = gate_payload(payload(entries=[EntryEdit(entry_id="exp-0", bullets=[*unchanged(smap, 3, 2, 1), invented, grounded, grounded, grounded])]), smap, FACTS)
    assert out.edits == 4 and out.fallback_ratio == 0.25 and out.use_base


def test_a_reorder_with_grounded_rewording_passes_and_invented_wording_beside_it_does_not():
    smap = parse_slots(sample_cv())
    reworded = SlotText(slot_id="exp-0-b0", text="Migrated 40 nightly jobs to Airflow, reducing failed runs by 35%.", fact_ids=[1])
    out = gate_payload(payload(entries=[EntryEdit(entry_id="exp-0", bullets=[*unchanged(smap, 3, 2, 1), reworded])]), smap, FACTS)
    assert out.edits == 1 and out.fallbacks == 0 and not out.use_base
    for text in ("Cut failed runs by 90% using Kubernetes.", "Led a team of 12 engineers at Contoso.", "Reduced cloud costs by $2 million."):
        invented = SlotText(slot_id="exp-0-b0", text=text, fact_ids=[1])
        out = gate_payload(payload(entries=[EntryEdit(entry_id="exp-0", bullets=[*unchanged(smap, 3, 2, 1), invented])]), smap, FACTS)
        assert out.use_base and text not in out.payload.model_dump_json(), text


def test_listing_one_bullet_first_is_a_reorder_because_the_rest_follow_it():
    smap = parse_slots(sample_cv())
    assert not gate_payload(payload(entries=[EntryEdit(entry_id="exp-0", bullets=unchanged(smap, 2))]), smap, FACTS).use_base
    assert gate_payload(payload(entries=[EntryEdit(entry_id="exp-0", bullets=unchanged(smap, 0))]), smap, FACTS).use_base

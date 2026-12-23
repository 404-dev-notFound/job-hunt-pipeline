import pytest
from contracts.models import EntryEdit, SkillsEdit, SlotText, TailoredCV

from jhp.cv.slots import EditError, Edits, EntryEdits, apply_edits, identity_payload, parse_slots, render_payload
from tests.cv.sample_tex import MODERNCV, SUMMARY, sample_cv


@pytest.fixture
def base():
    return sample_cv()


def test_parse_finds_expected_slots(base):
    smap = parse_slots(base)
    assert smap.summary is not None and smap.summary.text == SUMMARY
    ids = [e.id for e in smap.entries]
    assert ids[:2] == ["exp-0", "exp-1"]
    assert [b.id for b in smap.entries[0].bullets] == ["exp-0-b0", "exp-0-b1", "exp-0-b2", "exp-0-b3"]
    assert smap.entries[0].header.startswith("Data Engineer | Jan 2022 - Present")
    assert smap.entries[0].bullets[0].text.startswith("Led the migration of 40 nightly jobs to Airflow, cutting failed runs by 35%")
    assert smap.entries[0].contiguous
    assert [s.id for s in smap.skills] == ["skills-0", "skills-1"]
    assert smap.skills[0].items == ("Python", "SQL", "Bash") and smap.skills[1].sep == ", "


def test_identity_payload_byte_equal(base):
    smap = parse_slots(base)
    assert render_payload(smap, identity_payload(smap, 1)) == base
    assert apply_edits(smap, Edits()) == base


def test_identity_payload_byte_equal_crlf(base):
    crlf = base.replace("\n", "\r\n")
    smap = parse_slots(crlf)
    assert render_payload(smap, identity_payload(smap, 1)) == crlf


def test_header_immutable_and_everything_else_byte_equal(base):
    smap = parse_slots(base)
    payload = TailoredCV(
        summary=SlotText(slot_id="summary-0", text="Data engineer for logistics pipelines.", fact_ids=[1]),
        entries=[EntryEdit(entry_id="exp-0", bullets=[SlotText(slot_id="exp-0-b1", text="Built a Kafka service.", fact_ids=[2])],
                           dropped_slot_ids=["exp-0-b3"])],
        skills=[SkillsEdit(slot_id="skills-1", items=["Kafka", "Airflow"])],
    )
    out = render_payload(smap, payload)
    head = base[:smap.summary.inner[0]]
    assert out.startswith(head)
    assert out.endswith(base[smap.skills[1].inner[1]:])
    assert r"{Data Engineer}{Jan 2022 -- Present}" in out and "Northwind Freight Ltd" in out
    assert "Data engineer for logistics pipelines." in out
    assert out.index("Built a Kafka service.") < out.index("Led the migration")
    assert "Maintained the Postgres" not in out
    assert "Kafka, Airflow" in out
    assert render_payload(smap, payload) == out  # deterministic


def test_special_chars_escaped(base):
    smap = parse_slots(base)
    text = r"R&D 50% $5 #1 a_b {x} ~ ^ \input{x}"
    payload = TailoredCV(summary=SlotText(slot_id="summary-0", text=text, fact_ids=[1]), entries=[], skills=[])
    out = render_payload(smap, payload)
    assert r"R\&D 50\% \$5 \#1 a\_b \{x\} \textasciitilde{} \textasciicircum{} \textbackslash{}input\{x\}" in out
    assert "\\input{x}" not in out


def test_new_bullet_reorder_and_non_contiguous(base):
    smap = parse_slots(base)
    out = apply_edits(smap, Edits(entries={"exp-1": EntryEdits((("exp-1-b1", "Automated invoices."), (None, "New point."),
                                                                ("exp-1-b0", "Supported the weekly sales dashboard used by 12 store managers.")))}))
    assert out.index("Automated invoices.") < out.index("New point.") < out.index("Supported the weekly")
    assert out.count(r"\resumeItem{") == base.count(r"\resumeItem{") + 1
    with pytest.raises(EditError):
        apply_edits(smap, Edits(entries={"exp-9": EntryEdits(())}))
    with pytest.raises(EditError):
        apply_edits(smap, Edits(entries={"exp-0": EntryEdits((("exp-0-b9", "x"),))}))


def test_moderncv_slots():
    smap = parse_slots(MODERNCV)
    assert smap.summary is not None and smap.summary.text.startswith("Backend engineer")
    assert [b.id for b in smap.entries[0].bullets] == ["exp-0-b0", "exp-0-b1"]
    assert smap.entries[0].bullets[1].text == "Reduced settlement errors by 22% with a reconciliation job."
    assert smap.entries[0].header.startswith("2020-2024 | Backend Engineer")
    out = apply_edits(smap, Edits(entries={"exp-0": EntryEdits((("exp-0-b1", "Cut reconciliation errors."),))}))
    assert "\\item Cut reconciliation errors." in out and "Built the refund service" in out


def test_no_slots_in_plain_document():
    smap = parse_slots("\\documentclass{article}\\begin{document}Hello\\end{document}")
    assert smap.summary is None and not smap.entries and not smap.skills


def test_skills_items_are_escaped(base=None):
    smap = parse_slots(sample_cv())
    out = apply_edits(smap, Edits(skills={"skills-1": ("C#", "R&D", "100% remote", "a_b", "$5", "x^y", "~z")}))
    assert r"C\#, R\&D, 100\% remote, a\_b, \$5, x\textasciicircum{}y, \textasciitilde{}z" in out
    assert "C#," not in out.split("Platform:")[1]


def test_c1_control_characters_are_refused():
    import pytest as _pytest
    from jhp.cv.latex_text import UnrenderableText, escape_latex
    for ch in ("\u0085", "\u0080", "\u009f"):
        with _pytest.raises(UnrenderableText):
            escape_latex(f"a{ch}b")

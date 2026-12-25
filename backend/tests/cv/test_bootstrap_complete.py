"""The generated base CV carries every confirmed fact, in the right place, with editable slots."""
import re
from pathlib import Path

from contracts.models import FactCard

from jhp.cv.bootstrap import DENSITIES, bootstrap_base_tex
from jhp.cv.fact_groups import experience_months, with_entries
from jhp.cv.latex_policy import scan_tex
from jhp.cv.latex_text import latex_to_text
from jhp.cv.slots import identity_payload, parse_slots, render_payload
from tests.cv.alex_facts import ROWS, alex_cards

DOCKERFILE = Path(__file__).resolve().parents[3] / "render" / "Dockerfile"


def card(kind, data, status="confirmed", **more):
    return FactCard(kind=kind, data=data, status=status, provenance="user_typed", **more)


def body(tex):
    return tex.split(r"\begin{document}", 1)[1]


def values(data):
    for v in data.values():
        yield from (v if isinstance(v, list) else [v])


def test_every_value_of_every_fact_is_in_the_cv():
    text = latex_to_text(body(bootstrap_base_tex(alex_cards()))).replace("''", '"')
    missing = [v for _, data in ROWS for v in values(data) if str(v) not in text]
    assert missing == []


def test_sections_follow_the_source_cv_and_bullets_sit_under_their_entry():
    tex = bootstrap_base_tex(alex_cards())
    assert re.findall(r"\\section\*\{([^}]*)\}", tex) == ["Education", "Experience", "Projects", "Technical Skills", "Certifications", "Awards"]
    entries = {e.header: [b.text[:12] for b in e.bullets] for e in parse_slots(tex).entries}
    counts = {header.split(" | ")[0]: len(b) for header, b in entries.items()}
    assert counts == {
        "Fabrikam Institute of Technology, Springfield": 1, "AI Engineer": 5, "Machine Learning Intern": 5, "Security Data Intern": 3,
        "Neural Rainfall Downscaling & Flood Risk Maps for Coastal Cities": 4, "Robust Perception for Delivery Robots": 2,
        "Receipt Reader API": 1, "Fabrikam Certified Cloud Practitioner": 0, "Deep Learning Specialisation, Example Online Academy (5 courses)": 0,
        "Contoso Associate: Data Engineering": 0, "Winner, Springfield AI Hackathon": 1, "Dean's Research Scholarship": 1}
    assert "AI Engineer | Jun 2026 - Nov 2026 | Northwind" in entries
    assert "CGPA: 9.12" in next(iter(entries))


def test_slots_cover_bullets_and_skills_lines_and_identity_is_byte_equal():
    tex = bootstrap_base_tex(alex_cards())
    smap = parse_slots(tex)
    assert len(smap.bullet_slots) == 23 and len(smap.skills) == 6
    assert [s.label.rstrip(":") for s in smap.skills] == ["Languages", "ML & Deep Learning", "LLM Engineering", "Document AI", "Data / MLOps", "Security Privacy"]
    assert "Transformers (BERT, ViT)" in smap.skills[1].items  # a comma inside brackets does not split an item
    assert all(e.contiguous for e in smap.entries)
    assert render_payload(smap, identity_payload(smap, 1)) == tex


def test_the_render_image_checks_for_every_package_the_template_loads():
    """The image build fails when one is missing. Without that, no generated CV ever compiled and nothing said so."""
    checked = re.search(r"for name in ([a-z0-9 ]+); do", DOCKERFILE.read_text(encoding="utf-8")).group(1).split()
    loaded = set()
    for density in DENSITIES:
        tex = bootstrap_base_tex(alex_cards(), density)
        assert scan_tex(tex) == []
        loaded |= set(re.findall(r"\\usepackage(?:\[[^\]]*\])?\{([^}]*)\}", tex))
    assert loaded == set(checked)


def test_links_are_clickable_and_unsafe_link_text_stays_plain():
    cards = [card("contact", {"name": "Alex Example", "email": "a@example.com", "website": "https://alex.example.com/x"}),
             card("link", {"github": "github.com/alex_example"}), card("link", {"portfolio": "example.com/%7Balex}"})]
    tex = bootstrap_base_tex(cards)
    assert r"\href{https://github.com/alex_example}{github.com/alex\_example}" in tex
    assert r"\href{https://alex.example.com/x}{alex.example.com/x}" in tex
    assert r"example.com/\%7Balex\}" in tex and "{https://example.com/%7B" not in tex and scan_tex(tex) == []


def test_bullets_of_a_removed_job_never_move_to_the_job_above():
    cards = [card("contact", {"name": "Alex Example"}), card("experience", {"role": "Engineer", "employer": "Northwind"}),
             card("bullet", {"text": "Northwind work item."}), card("experience", {"role": "Clerk", "employer": "Contoso"}, status="rejected"),
             card("bullet", {"text": "Contoso work item."})]
    tex = bootstrap_base_tex(cards)
    assert "Northwind work item." in tex and "Contoso" not in tex


def test_named_owner_wins_over_position_and_two_roles_at_one_employer_do_not_share_bullets():
    cards = [card("contact", {"name": "Alex Example"}),
             card("experience", {"role": "Lead", "employer": "Northwind"}), card("experience", {"role": "Engineer", "employer": "Northwind"}),
             card("bullet", {"text": "Led the group.", "entry": "Lead | Northwind"}), card("bullet", {"text": "Wrote the code."}),
             card("bullet", {"text": "Ran a stall.", "employer": "Unknown Fair"})]
    entries = parse_slots(bootstrap_base_tex(cards)).entries
    assert [[b.text for b in e.bullets] for e in entries] == [["Led the group."], ["Wrote the code."], ["Ran a stall."]]
    assert r"\section*{Additional Information}" in bootstrap_base_tex(cards)


def test_text_above_the_first_entry_is_the_summary_and_nothing_is_invented():
    lead = "Engineer who builds document systems for logistics teams."
    cards = [card("contact", {"name": "Alex Example"}), card("bullet", {"text": lead}), card("experience", {"role": "Engineer", "employer": "Northwind"})]
    smap = parse_slots(bootstrap_base_tex(cards))
    assert smap.summary and smap.summary.text == lead
    assert "Summary" not in bootstrap_base_tex(alex_cards())


def test_unknown_keys_other_kinds_and_odd_characters_are_kept():
    cards = [card("contact", {"name": "Łukasz Example"}),
             card("experience", {"title": "Engineer", "company": "Northwind", "start": "2024-03", "end": None, "team_size": 4, "location": "Springfield"}),
             card("bullet", {"text": "Raised recall → 90% (≥ target) [internal] 🚀"}), card("bullet", {"text": "[Lead] Kept brackets"}),
             card("language", {"name": "Spanish", "level": "B2"}), card("skill", {"name": "Python"}), card("skill", {"skill": "Rust"}),
             card("skill", {"category": "Cloud", "items": ["AWS", "GCP"]}), card("metric", {"name": "Uptime", "value": "99.9%"}),
             card("certification", {"name": "Example Cert", "issuer": "Example Org", "year": 2024})]
    tex = bootstrap_base_tex(cards)
    text = latex_to_text(body(tex))
    for wanted in ("Lukasz Example", "Mar 2024 - Present", "Team size: 4", "Springfield", "Raised recall -> 90% (>= target) [internal]",
                   "[Lead] Kept brackets", "Spanish (B2)", "Skills: Python, Rust", "Cloud: AWS, GCP", "Uptime: 99.9%", "Example Org", "2024"):
        assert wanted in text, wanted


def test_missing_end_date_is_not_turned_into_present():
    cards = [card("contact", {"name": "Alex Example"}), card("experience", {"role": "Engineer", "employer": "Northwind", "start_date": "Jan 2024"})]
    assert "Present" not in bootstrap_base_tex(cards) and "Jan 2024" in bootstrap_base_tex(cards)


def test_experience_months_and_entry_names_for_the_gate():
    assert experience_months(alex_cards()) == 14
    named = {c.id: c.data.get("entry") for c in with_entries(alex_cards()) if c.kind == "bullet"}
    assert named[7] == "Northwind" and named[13] == "Contoso Logistics (CX)" and named[23].startswith("Neural Rainfall")

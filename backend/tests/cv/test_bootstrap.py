import shutil

import pytest
from contracts.models import FactCard

from jhp.cv.bootstrap import bootstrap_base_tex
from jhp.cv.latex_policy import scan_tex
from jhp.cv.slots import identity_payload, parse_slots, render_payload


def card(kind, data, status="confirmed"):
    return FactCard(kind=kind, data=data, status=status, provenance="cv_quote")


FACTS = [
    card("contact", {"name": "Alex Rivera", "email": "alex.rivera@example.com", "phone": "+1 555 010 0100"}),
    card("experience", {"employer": "Northwind & Sons Ltd", "title": "Data Engineer", "start": "2022-01", "end": None, "location": "Springfield"}),
    card("bullet", {"text": "Cut failed runs by 35% across 40 jobs.", "employer": "Northwind & Sons Ltd"}),
    card("bullet", {"text": "Wrote runbooks for the team.", "entry": "Data Engineer | Northwind & Sons Ltd"}),
    card("bullet", {"text": "Names no employer: belongs to the entry above."}),
    card("education", {"institution": "Fabrikam State University", "degree": "B.S. Information Systems", "start": "2015", "end": "2019"}),
    card("skill", {"name": "Python"}),
    card("skill", {"name": "C#"}),
    card("skill", {"name": "Rejected skill"}, status="unverified"),
]


def test_bootstrap_builds_safe_slotted_tex_from_confirmed_facts_only():
    tex = bootstrap_base_tex(FACTS)
    assert scan_tex(tex) == []
    assert "Rejected skill" not in tex and "Names no employer" in tex
    assert r"Northwind \& Sons Ltd" in tex and r"Cut failed runs by 35\% across 40 jobs." in tex and "Jan 2022 - Present" in tex
    smap = parse_slots(tex)
    assert [e.id for e in smap.entries][:1] == ["exp-0"] and len(smap.entries[0].bullets) == 3
    assert smap.skills[0].items == ("Python", r"C#") or smap.skills[0].items == ("Python", "C#")
    assert render_payload(smap, identity_payload(smap, 1)) == tex


def test_bootstrap_escapes_hostile_values():
    hostile = [card("contact", {"name": "Eve \\write18{id}", "email": "e@example.com"}),
               card("experience", {"employer": "Evil}\\input{/etc/passwd}", "title": "x"})]
    tex = bootstrap_base_tex(hostile)
    assert scan_tex(tex) == [] and "\\write18" not in tex.replace("\\textbackslash{}write18", "")


def test_bootstrap_requires_a_named_contact():
    with pytest.raises(ValueError):
        bootstrap_base_tex([card("skill", {"name": "Python"})])


@pytest.mark.slow
@pytest.mark.skipif(shutil.which("pdflatex") is None, reason="pdflatex not installed")
def test_bootstrap_compiles(tmp_path):
    import subprocess
    (tmp_path / "main.tex").write_text(bootstrap_base_tex(FACTS), encoding="utf-8")
    proc = subprocess.run(["pdflatex", "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error", "main.tex"], cwd=tmp_path,
                          capture_output=True, timeout=180)
    assert proc.returncode == 0 and (tmp_path / "main.pdf").exists()


def test_bullets_attach_only_to_the_exact_owner():
    facts = [
        card("contact", {"name": "Alex Rivera"}),
        card("experience", {"employer": "Acme", "title": "Engineer", "start": "2020-01"}),
        card("experience", {"employer": "Acme Robotics Holdings", "title": "Lead", "start": "2022-01"}),
        card("bullet", {"text": "Shipped the Acme robot arm.", "employer": "Acme Robotics Holdings"}),
    ]
    tex = bootstrap_base_tex(facts)
    smap = parse_slots(tex)
    assert [len(e.bullets) for e in smap.entries] == [0, 1] and smap.entries[1].header.startswith("Lead")

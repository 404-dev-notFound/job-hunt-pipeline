from pathlib import Path

import pytest
from tests.cv.sample_tex import MODERNCV, sample_cv

from jhp.cv.cv_guard import check_tex

BASE = (Path(__file__).parent.parent / "fixtures" / "base_cv.tex").read_text(encoding="utf-8")
ROLE_A_BULLET_1 = r"\resumeItem{Reduced average ticket resolution time by 41\%"
ROLE_A_BULLET_2 = r"\resumeItem{Replaced the analytics team's manual month-end export"


def test_unchanged_base_passes():
    assert check_tex(BASE, BASE) == []


def test_reordered_bullets_and_reworded_summary_pass():
    first = BASE.index(ROLE_A_BULLET_1)
    second = BASE.index(ROLE_A_BULLET_2)
    line1 = BASE[first:BASE.index("\n", first)]
    line2 = BASE[second:BASE.index("\n", second)]
    swapped = BASE.replace(line1, "@@1").replace(line2, line1).replace("@@1", line2)
    swapped = swapped.replace("AI Engineer who ships production LLM", "AI Engineer focused on production LLM")
    assert check_tex(BASE, swapped) == []


def test_changed_phone_is_rejected():
    bad = BASE.replace("+1 555 010 0199", "+1 555 000 0000")
    assert any("header" in p for p in check_tex(BASE, bad))


def test_new_number_is_rejected():
    bad = BASE.replace("Maintained the nightly data-sync jobs.",
                       "Maintained the nightly data-sync jobs, cutting failures by 99\\%.")
    assert any("99" in p for p in check_tex(BASE, bad))


def test_spacing_numbers_are_ignored():
    tweaked = BASE.replace("\\vspace{-15pt}", "\\vspace{-12pt}", 1)
    assert check_tex(BASE, tweaked) == []


def test_swapped_roles_are_rejected():
    title_a = "{Applied ML Engineer}{Mar 2024 -- Oct 2025}"
    title_b = "{Data Analyst}{Jul 2022 -- Feb 2024}"
    role_a = BASE.index(title_a)
    role_b = BASE.index(title_b)
    bad = BASE[:role_a] + BASE[role_a:].replace(title_a, "{X}", 1)
    bad = bad.replace(title_b, title_a, 1)
    bad = bad.replace("{X}", title_b, 1)
    assert role_b > role_a
    assert any("subheading" in p for p in check_tex(BASE, bad))


def test_section_order_change_is_rejected():
    bad = BASE.replace("\\section{Awards}", "\\section{Prizes}")
    assert any("section" in p for p in check_tex(BASE, bad))


@pytest.mark.parametrize("raw", ["R&D", "issue #4", "up 10% more"])
def test_unescaped_special_chars_are_rejected(raw):
    bad = BASE.replace("Maintained the nightly data-sync jobs.",
                       f"Maintained the nightly data-sync jobs ({raw}).")
    assert any("unescaped" in p for p in check_tex(BASE, bad))


def test_comment_lines_are_allowed():
    ok = BASE.replace("\\section{Projects}", "% tailored for Acme\n\\section{Projects}")
    assert check_tex(BASE, ok) == []

def test_line_endings_do_not_matter():
    assert check_tex(BASE.replace("\n", "\r\n"), BASE) == []
    assert check_tex(BASE, BASE.replace("\n", "\r\n")) == []


@pytest.mark.parametrize("cmd", [r"\write18{calc}", r"\input{secrets}", r"\include{x}", r"\openout\f=x"])
def test_dangerous_commands_are_rejected(cmd):
    bad = BASE.replace(r"\section{Projects}", cmd + "\n" + r"\section{Projects}")
    assert any("command" in p for p in check_tex(BASE, bad))


def test_generic_mode_for_files_without_the_marker():
    base = sample_cv()
    assert check_tex(base, base) == []
    assert any("header" in p for p in check_tex(base, base.replace("+1 555 010 0100", "+1 555 999 0000")))
    assert any("subheading" in p for p in check_tex(base, base.replace("Northwind Freight Ltd", "Initech")))
    assert any("new numbers" in p for p in check_tex(base, base.replace("Wrote runbooks", "Wrote 77 runbooks")))
    assert check_tex(MODERNCV, MODERNCV) == []
    assert any("subheading" in p for p in check_tex(MODERNCV, MODERNCV.replace("Tailwind Payments", "Other Co")))


@pytest.mark.parametrize("cmd", [r"\csname x\endcsname", r"\scantokens{x}", r"\directlua{x}", r"\verb|x|"])
def test_more_dangerous_commands_are_rejected(cmd):
    bad = BASE.replace(r"\section{Projects}", cmd + "\n" + r"\section{Projects}")
    assert any("command" in p for p in check_tex(BASE, bad))

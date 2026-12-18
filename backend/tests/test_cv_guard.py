from pathlib import Path

import pytest

from cv_guard import build_cv, check_tex, tailor_or_fallback

BASE = (Path(__file__).parent / "fixtures" / "base_cv.tex").read_text(encoding="utf-8")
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


@pytest.mark.slow
def test_base_builds_within_page_limit(tmp_path):
    tex = tmp_path / "cv.tex"
    tex.write_text(BASE, encoding="utf-8")
    ok, result = build_cv(str(tex), max_pages=2)
    assert ok, result
    assert Path(result).exists()


@pytest.mark.slow
def test_overlong_cv_fails_build(tmp_path):
    padding = "\n".join("        \\resumeItem{Maintained the nightly data-sync jobs.}"
                        for _ in range(60))
    long_tex = BASE.replace("\\resumeItem{Maintained the nightly data-sync jobs.}",
                            padding, 1)
    tex = tmp_path / "cv.tex"
    tex.write_text(long_tex, encoding="utf-8")
    ok, result = build_cv(str(tex), max_pages=2)
    assert not ok and "pages" in result


@pytest.mark.slow
def test_tailor_or_fallback_uses_base_on_bad_cv(tmp_path):
    bad = BASE.replace("+1 555 010 0199", "+1 555 000 0000")
    out = tailor_or_fallback(BASE, bad, str(tmp_path))
    assert out["cv_flag"].startswith("CV: base used")
    assert Path(out["cv_path"]).exists()
    assert "+1 555 010 0199" in (tmp_path / "cv.tex").read_text(encoding="utf-8")


@pytest.mark.slow
def test_tailor_or_fallback_keeps_good_cv(tmp_path):
    good = BASE.replace("AI Engineer who ships production LLM", "AI Engineer focused on production LLM")
    out = tailor_or_fallback(BASE, good, str(tmp_path))
    assert out["cv_flag"] == "tailored"
    assert "focused on production LLM" in (tmp_path / "cv.tex").read_text(encoding="utf-8")
    assert not (tmp_path / "cv.aux").exists()


def test_line_endings_do_not_matter():
    assert check_tex(BASE.replace("\n", "\r\n"), BASE) == []
    assert check_tex(BASE, BASE.replace("\n", "\r\n")) == []


@pytest.mark.parametrize("cmd", [r"\write18{calc}", r"\input{secrets}", r"\include{x}", r"\openout\f=x"])
def test_dangerous_commands_are_rejected(cmd):
    bad = BASE.replace(r"\section{Projects}", cmd + "\n" + r"\section{Projects}")
    assert any("command" in p for p in check_tex(BASE, bad))

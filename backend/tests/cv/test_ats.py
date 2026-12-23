from jhp.cv.ats_check import ats_check, find_non_ascii_date_ranges, normalize_text

BODY = "Alex Rivera alex.rivera@example.com Data Engineer Northwind Freight. " * 6


def codes(checks, severity=None):
    return {c.code for c in checks if severity in (None, c.severity)}


def test_en_dash_date_fails():
    text = BODY + "\nData Engineer Jan 2022 \u2013 2024\n"
    assert find_non_ascii_date_ranges(text)
    assert "ats_unicode_date_dash" in codes(ats_check(text, 1, max_pages=2), "block")


def test_ascii_dates_and_quantity_ranges_pass():
    text = BODY + "\n2022 - 2024\nEUR 1500\u20132000 budget\n2000-5000 requests\n"
    assert ats_check(text, 1, max_pages=2) == []


def test_inherited_defect_is_only_a_warning():
    text = BODY + "\nJan 2022 \u2013 2024\n"
    assert codes(ats_check(text, 1, max_pages=2, base_text=text), "warn") == {"ats_unicode_date_dash"}


def test_pages_text_and_contact():
    assert "too_many_pages" in codes(ats_check(BODY, 3, max_pages=2))
    assert "ats_no_text" in codes(ats_check("short", 1, max_pages=2))
    assert "ats_contact_missing" in codes(ats_check(BODY, 1, max_pages=2, required=["jane@example.org"]))
    assert ats_check(BODY, 1, max_pages=2, required=["alex.rivera@example.com"]) == []


def test_normalize_folds_typography():
    assert normalize_text("Master\u2019s  degree \u2013 2016") == "Master's degree - 2016"


def test_inherited_range_matches_even_when_layout_neighbours_differ():
    base = BODY + "\nData Engineer   Jan 2022 \u2013 Present\n"
    tailored = BODY + "\nExperience Jan 2022 \u2013 Present Springfield\n"
    assert codes(ats_check(tailored, 1, max_pages=2, base_text=base), "block") == set()
    assert codes(ats_check(tailored + "\nJun 2019 \u2013 Dec 2021\n", 1, max_pages=2, base_text=base), "block") == {"ats_unicode_date_dash"}


def test_worker_side_cv_code_never_parses_pdfs():
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "jhp"
    for path in list((root / "cv").glob("*.py")) + list((root / "drafts").glob("*.py")) + list((root / "api" / "routers").glob("cv.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        names |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
        assert not names & {"pypdf", "PyPDF2", "fitz", "pdfminer"}, path.name

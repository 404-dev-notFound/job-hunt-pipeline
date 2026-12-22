import csv
import io

import pytest

from jhp.integrations.sheet_safe import escape_cell, escape_row


@pytest.mark.parametrize("text", ["=1+1", "+1", "-1+2", "@SUM(A1)", "\t=1", "\r=1", "\n=1", " =HYPERLINK(\"http://x\")", "  @x", "=cmd|' /C calc'!A0"])
def test_formula_triggers_are_prefixed_with_a_quote(text):
    assert escape_cell(text) == "'" + text


@pytest.mark.parametrize("value", ["Machine Learning Engineer", "", "a=b", "x+y", "2 - 3", "name@example.com", 5, -3, 2.5, None, True])
def test_ordinary_values_are_untouched(value):
    assert escape_cell(value) == value


def test_rows_and_a_real_csv_round_trip_never_start_with_a_trigger():
    row = escape_row(["=1+1", "ok", 7, "@evil", "-2"])
    out = io.StringIO()
    csv.writer(out).writerow(row)
    parsed = next(csv.reader(io.StringIO(out.getvalue())))
    assert all(not cell.startswith(("=", "+", "-", "@", "\t", "\r")) for cell in parsed if isinstance(cell, str))
    assert parsed[0] == "'=1+1" and parsed[2] == "7"

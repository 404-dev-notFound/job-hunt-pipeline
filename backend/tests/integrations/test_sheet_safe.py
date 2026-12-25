import csv
import io
import random
import sys
import unicodedata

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


# ------------------------------------------------------------------------------------------------ properties over all of Unicode

TRIGGERS = "=+-@"
EVERY_CHARACTER = [chr(n) for n in range(sys.maxunicode + 1) if not 0xD800 <= n <= 0xDFFF]
LOOKALIKES = [c for c in EVERY_CHARACTER if unicodedata.normalize("NFKC", c)[:1] in tuple(TRIGGERS)] + ["\u2212"]
INVISIBLE = [c for c in EVERY_CHARACTER if c.isspace() or unicodedata.category(c) in ("Cc", "Cf", "Zs", "Zl", "Zp")]


def is_neutral(cell: str) -> bool:
    return cell.startswith("'")


def test_the_character_lists_of_these_properties_are_not_vacuous():
    assert {"=", "\uff1d", "\ufe66", "\uff0b", "\uff0d", "\ufe63", "\uff20", "\ufe6b"} <= set(LOOKALIKES)
    assert {" ", "\t", "\r", "\n", "\x00", "\x1e", "\xa0", "\u3000", "\u200b", "\u202e", "\ufeff"} <= set(INVISIBLE)


def test_every_lookalike_of_a_trigger_is_escaped():
    assert [hex(ord(c)) for c in LOOKALIKES if not is_neutral(escape_cell(c + "1+1"))] == []


def test_every_invisible_character_in_front_of_a_trigger_is_seen_through():
    assert [hex(ord(c)) for c in INVISIBLE for t in TRIGGERS if not is_neutral(escape_cell(c + t + "1"))] == []


@pytest.mark.parametrize("text", [
    '"=1+1"', '  "=1"', '""=1', '" =1', "\uff02=1", "\xa0=1", "\u3000\uff1d1", "\ufeff=1", "\x1e=1", "\x00=1", "\u200b\u200b@x", "\u034f=1",
    "\ufe0f=1", "\u3164=1", "\u2800=1", "\t", "\r", "\n", "\ttext", "\r\ntext", "\u2212 1", "\u2a751"])
def test_known_ways_around_a_prefix_check(text):
    assert escape_cell(text) == "'" + text


def test_random_mixtures_of_invisible_characters_quotes_and_triggers():
    rng = random.Random(20261225)
    for _ in range(5000):
        front = "".join(rng.choice([*INVISIBLE, '"']) for _ in range(rng.randrange(6)))
        text = front + rng.choice(LOOKALIKES) + rng.choice(["1+1", "cmd|' /C calc'!A0", "HYPERLINK(\"https://example.com\")", ""])
        escaped = escape_cell(text)
        assert escaped == "'" + text, ascii(text)
        assert escape_cell(escaped) == escaped, "escaping twice changes nothing"


@pytest.mark.parametrize("text", [
    "\u00dcber GmbH", "\u5de5\u7a0b\u5e08", "\u0645\u0647\u0646\u062f\u0633", '"Quoted" company', "\u2013 dash", "\u2022 bullet", "(=x)", "1-2", "a\t=b", " plain", "\ufeffplain",
    "'tis", "#1 company", "C++", "\u20ac50k - \u20ac60k"])
def test_ordinary_text_in_any_script_is_untouched(text):
    assert escape_cell(text) == text


def test_a_very_long_invisible_prefix_is_handled_in_linear_time():
    assert is_neutral(escape_cell("\u200b" * 200_000 + "=1"))


# ------------------------------------------------------------------------------------------------ the export uses it

def test_the_export_workbook_has_no_formula_cell_and_survives_control_characters():
    from openpyxl import load_workbook

    from jhp.export.workbook import build_workbook

    hostile = [c + "=1+1" for c in ("", " ", "\t", "\xa0", "\u3000", "\ufeff", "\u200b", '"', "\x1e", "\x00", "\x0b")] + ["\uff1d1+1", "\uff20x"]
    book = load_workbook(io.BytesIO(build_workbook({"Jobs": (("role", "=header"), [[text, "a\x07b"] for text in hostile])})))
    cells = list(book["Jobs"].iter_rows(values_only=True))
    assert cells[0] == ("role", "'=header") and len(cells) == len(hostile) + 1
    assert all(is_neutral(row[0]) and row[1] == "ab" for row in cells[1:])
    assert all(cell.data_type == "s" for row in book["Jobs"].iter_rows() for cell in row)

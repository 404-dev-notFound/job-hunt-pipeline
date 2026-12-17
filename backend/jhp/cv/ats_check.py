"""ATS checks on a compiled CV's text layer: ASCII date ranges, page count, contact present, readable text.

Portions derived from ai-job-search (c) Mads Lorentzen, MIT licence: the text-layer folding and the
non-ASCII date range detection of tools/verify_pdf.py (05-cv-templates.md, "Date fields must be ASCII ranges").
The checks take extracted text, so the same code runs on pypdf output and on the render sidecar's pdftotext output.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from io import BytesIO

from contracts.models import GuardCheck
from pypdf import PdfReader

MIN_TEXT_CHARS = 200
MAX_PDF_PAGES_READ = 10


# Typographic substitutions the moderncv/cover.cls templates produce from plain
# source text, mapped back to what a user types into --contains. LaTeX ligatures
# ' into U+2019 and -- into U+2013, so "Master's degree" and "2016-2024" are
# absent from the text layer of a CV that plainly contains them (#385). Applied
# to both sides of the comparison; the extracted dump is never rewritten.
TYPOGRAPHIC_FOLDS = str.maketrans(
    {
        "\u2018": "'",  # ` -> quoteleft
        "\u2019": "'",  # ' -> quoteright (the possessive apostrophe)
        "\u201c": '"',  # `` -> quotedblleft
        "\u201d": '"',  # '' -> quotedblright
        "\u2013": "-",  # -- -> endash (the \cventry date-range case)
        "\u2014": "-",  # --- -> emdash
        "\u00a0": " ",  # ~ -> no-break space
    }
)


def normalize_text(text):
    """Fold a string for comparison: NFC, typographic punctuation, whitespace.

    NFC covers the pdflatex text layer, which without T1 font encoding stores
    accented letters decomposed (`e` + U+0300) while a user types them
    precomposed (U+00E8); both forms fold to the same string (#384). The fold
    applies to what is compared, never to what is dumped: the date-range rule in
    `05-cv-templates.md` still needs the raw en-dash visible in `--dump-text`.
    """
    text = unicodedata.normalize("NFC", text).translate(TYPOGRAPHIC_FOLDS)
    return " ".join(text.split())


# Dash-like code points a year must never be joined to in a date range. U+2013 is
# what LaTeX makes from `--` and what the documented Workday import dropped; the
# rest are the other Unicode dashes and the minus sign, which a parser that splits
# a range only on U+002D treats the same way.
NON_ASCII_DASHES = "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"
# A year is four digits standing alone: without the digit boundaries, `2000`
# inside `120000` or `12000` made a budget or throughput range read as a date.
_YEAR = r"(?<!\d)(?:19|20)\d{2}(?!\d)"
# Horizontal whitespace only between the year and the dash: `\s*` also matched
# a newline, so a year ending one line joined a dash opening the next (a bullet,
# a wrapped prose line) and an ASCII date was reported as U+2013.
NON_ASCII_DATE_RANGE = re.compile(
    rf"{_YEAR}[^\S\n]*[{NON_ASCII_DASHES}]|[{NON_ASCII_DASHES}][^\S\n]*{_YEAR}"
)
# The whitespace-delimited tokens touching the dash on either side. A range whose
# two ends are both BARE numbers is a date only when both are years: `EUR 1500-2000`
# and `2000-5000 requests/s` are quantities that happen to contain a year-shaped
# number, and the guide tells users to keep `--` in exactly those. A composite
# token (`03/2016`, `01.2016`, `2016-03`, `2016/17`) is not a bare number, so a
# numerically formatted date range still falls through to the year rule.
_TOKEN_BEFORE = re.compile(r"(\S+)[^\S\n]*$")
_TOKEN_AFTER = re.compile(r"^[^\S\n]*(\S+)")
_BARE_NUMBER = re.compile(r"\d+(?:[.,]\d+)*[kKmM%]?")
_BARE_YEAR = re.compile(r"(?:19|20)\d{2}")
_OUTER_PUNCTUATION = ".,;:!?()[]{}\"'"


def _bare_number(token):
    """The token with outer punctuation stripped, if it is a bare number, else None.

    A dotted or comma-separated token whose groups include a year (`01.2016`,
    `31.07.2024`) is a date written numerically, not a quantity, and is left to
    the year rule; `1,234.56` and `2.0M` have no year group and stay numbers.
    """
    core = token.strip(_OUTER_PUNCTUATION)
    if not _BARE_NUMBER.fullmatch(core):
        return None
    groups = re.split(r"[.,]", core.rstrip("kKmM%"))
    if len(groups) > 1 and any(_BARE_YEAR.fullmatch(g) for g in groups):
        return None
    return core


def _currency_amount(token):
    """A numeric amount with an attached Unicode currency symbol, or None."""
    core = token.strip(_OUTER_PUNCTUATION)
    if core and unicodedata.category(core[0]) == "Sc":
        core = core[1:]
    elif core and unicodedata.category(core[-1]) == "Sc":
        core = core[:-1]
    else:
        return None
    return core if _BARE_NUMBER.fullmatch(core) else None


_TWO_DIGIT_YEAR = re.compile(r"\d{2}")


def _quantity_range(line, dash_index):
    """True when both sides of the dash are bare numbers and not a date pair.

    A date pair is two years (`2016-2024`) or a year and a two-digit year
    (`2016-17`, `2019-20`): the short form is how academic years and seasons
    are written, and it was caught before the quantity rule existed. Anything
    else with bare numbers on both sides is a quantity (`1500-2000`,
    `2000-5000`) and is left alone. An attached currency symbol makes a
    numeric pair an amount range, even when both amounts resemble years.
    """
    before = _TOKEN_BEFORE.search(line[:dash_index])
    after = _TOKEN_AFTER.search(line[dash_index + 1 :])
    if not before or not after:
        return False
    left_money, right_money = _currency_amount(before.group(1)), _currency_amount(after.group(1))
    left, right = left_money or _bare_number(before.group(1)), right_money or _bare_number(after.group(1))
    if left_money is not None or right_money is not None:
        return left is not None and right is not None
    if left is None or right is None:
        return False
    if _BARE_YEAR.fullmatch(left) and (_BARE_YEAR.fullmatch(right) or _TWO_DIGIT_YEAR.fullmatch(right)):
        return False
    return True


def find_non_ascii_date_ranges(text):
    """Return (line, dash) for every year joined to a non-ASCII dash in raw text.

    Works on the raw text layer, never on `normalize_text()` output: the fold
    maps U+2013 back to `-` so `--contains "2016-2024"` can match what the
    template renders, which is exactly why `--contains` cannot see this defect.
    A year on either side of the dash is enough ("Mar 2016 - Jul 2016",
    "2016 - Present"), so the check is locale-agnostic. A range whose two ends
    are both bare numbers is a date only when both are years: "EUR 600k-1M",
    "EUR 1500-2000" and "2000-5000 requests/s" are quantities and are left
    alone, while a numerically formatted date ("03/2016-07/2024", "2016-03-2024-07")
    is not a bare number on either side and is still caught.
    """
    hits = []
    for match in NON_ASCII_DATE_RANGE.finditer(text):
        dash = next(c for c in match.group(0) if c in NON_ASCII_DASHES)
        line_start = text.rfind("\n", 0, match.start()) + 1
        line_end = text.find("\n", match.end())
        line_end = line_end if line_end != -1 else len(text)
        line = text[line_start:line_end]
        if _quantity_range(line, match.start() + match.group(0).index(dash) - line_start):
            continue
        hits.append((" ".join(line.split()), dash))
    return hits


def pdf_text(pdf: bytes) -> tuple[str, int]:
    """(text layer, page count) of a PDF this app produced. Raises ValueError on an unreadable file."""
    try:
        reader = PdfReader(BytesIO(pdf))
        pages = len(reader.pages)
        text = "\n".join((p.extract_text() or "") for p in reader.pages[:MAX_PDF_PAGES_READ])
    except Exception as exc:
        raise ValueError("the compiled PDF could not be read") from exc
    return text, pages


def _check(code: str, severity: str, message: str) -> GuardCheck:
    return GuardCheck(code=code, severity=severity, message=message[:300])


def ats_check(text: str, pages: int, *, max_pages: int, required: Sequence[str] = (), base_text: str | None = None) -> list[GuardCheck]:
    """Findings for a tailored CV's text layer. `base_text` (the base CV's layer) separates defects the user already had."""
    out: list[GuardCheck] = []
    normalized = normalize_text(text)
    if len(normalized) < MIN_TEXT_CHARS:
        out.append(_check("ats_no_text", "block", f"the text layer has only {len(normalized)} characters"))
    if pages > max_pages:
        out.append(_check("too_many_pages", "block", f"the CV is {pages} pages (max {max_pages})"))
    for needle in required:
        if needle and normalize_text(needle) not in normalized:
            out.append(_check("ats_contact_missing", "block", "a contact detail is missing from the text layer"))
    inherited = {line for line, _ in find_non_ascii_date_ranges(base_text)} if base_text else set()
    for line, dash in find_non_ascii_date_ranges(text):
        severity = "warn" if line in inherited else "block"
        out.append(_check("ats_unicode_date_dash", severity, f"date range joined by U+{ord(dash):04X}: {line[:60]}"))
    return out

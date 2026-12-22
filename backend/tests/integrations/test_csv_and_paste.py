from __future__ import annotations

import pytest

from contracts import tables
from contracts.models import parse_inbox_payload
from jhp.integrations.csv_import import MAX_CSV_BYTES, MAX_ROWS, parse_csv
from jhp.integrations.paste import PasteError, posting_from_text

from .conftest import table_rows

GOOD = (
    "title,company,url,location,description,posted,workplace,salary\n"
    "ML Engineer,Acme Example Ltd,https://jobs.example.com/1,Example City,Build models,2026-12-01,hybrid,AED 10k\n"
    "Data Analyst,Globex,https://jobs.example.com/2,,,,,\n"
)


def test_csv_rows_become_postings_and_bad_rows_are_reported():
    csv_text = GOOD + "No Url Role,Initech,,,,,,\nBad Url,Initech,http://jobs.example.com/3,,,,,\n,NoTitle,https://jobs.example.com/4,,,,,\n"
    postings, errors = parse_csv(csv_text.encode())
    assert [p.title for p in postings] == ["ML Engineer", "Data Analyst"]
    assert postings[0].workplace == "hybrid" and postings[0].posted_at.year == 2026 and postings[0].origin == "import"
    assert len(errors) == 3 and errors[0].startswith("row 4:") and all(len(e) <= 200 for e in errors)


def test_csv_header_aliases_and_bom():
    postings, errors = parse_csv("﻿Job Title;Employer;Link\nQA Lead;Initech;https://jobs.example.com/9\n".encode("utf-8"))
    assert [p.title for p in postings] == ["QA Lead"] and not errors


def test_csv_missing_required_columns_is_one_error():
    postings, errors = parse_csv(b"foo,bar\n1,2\n")
    assert postings == [] and errors == ["missing required columns: title, company, url"]


def test_csv_size_and_row_limits():
    with pytest.raises(ValueError, match="too large"):
        parse_csv(b"title,company,url\n" + b"x" * MAX_CSV_BYTES)
    rows = "".join(f"T{i},C,https://jobs.example.com/{i}\n" for i in range(MAX_ROWS + 20))
    postings, errors = parse_csv(("title,company,url\n" + rows).encode())
    assert len(postings) == MAX_ROWS and any("row limit" in e for e in errors)


def test_csv_hostile_cells_are_data_only():
    row = '"=HYPERLINK(""http://x"")",@Evil,https://jobs.example.com/1,<script>x</script>,"<img src=x onerror=1>hello"\n'
    postings, errors = parse_csv(("title,company,url,location,description\n" + row).encode())
    assert not errors
    p = postings[0]
    assert p.title.startswith("HYPERLINK") and p.company == "Evil"
    assert "<script" not in (p.location or "") and "<img" not in p.description_text and "hello" in p.description_text


def test_csv_huge_field_is_rejected_row_not_crash():
    big = "A" * 300000
    postings, errors = parse_csv(f"title,company,url,description\nT,C,https://jobs.example.com/1,{big}\n".encode())
    assert postings == [] and errors


def test_paste_text_extracts_labelled_fields_and_first_https_url():
    text = "Title: Staff ML Engineer\nCompany: Acme Example Ltd\nLocation: Example City\nApply at https://jobs.example.com/apply/9 now\nWe build things."
    p = posting_from_text(text)
    assert (p.title, p.company, p.location, p.url, p.origin) == (
        "Staff ML Engineer", "Acme Example Ltd", "Example City", "https://jobs.example.com/apply/9", "paste")
    assert "We build things." in p.description_text


def test_paste_text_without_labels_or_url_still_lands_with_placeholders():
    p = posting_from_text("Senior Backend Engineer at Initech Sample\nPython and Go")
    assert p.title == "Senior Backend Engineer" and p.company == "Initech Sample"
    assert p.url.startswith("https://pasted.invalid/") and len(p.url) < 80
    assert posting_from_text("Senior Backend Engineer at Initech Sample\nPython and Go").url == p.url  # stable -> idempotent


def test_paste_empty_or_html_is_refused():
    with pytest.raises(PasteError):
        posting_from_text("   \n  ")
    p = posting_from_text("<p>Role</p><script>x</script>")
    assert "<" not in p.description_text and "x()" not in p.description_text


def test_paste_ignores_non_https_and_intranet_urls():
    p = posting_from_text("Role\nhttp://jobs.example.com/a https://127.0.0.1/x https://intranet/y")
    assert p.url.startswith("https://pasted.invalid/")


def test_services_import_and_paste_write_to_inbox_and_tasks(engine, clock):
    from jhp.integrations.services import SourceImporter

    importer = SourceImporter(engine, clock)
    result = importer.import_csv(GOOD.encode())
    assert result.accepted == 2 and result.rejected == 0
    again = importer.import_csv(GOOD.encode())
    assert again.accepted == 0  # idempotent: same URLs are not queued twice
    rows = table_rows(engine, tables.inbox)
    assert len(rows) == 2 and parse_inbox_payload(rows[0]["payload"]).title == "ML Engineer"

    accepted = importer.paste_text("Title: A role\nCompany: Org")
    assert accepted.status == "queued" and accepted.inbox_id and accepted.task_id is None
    url_accepted = importer.paste_url("https://jobs.example.com/acme/openings/1042")
    assert url_accepted.task_id and url_accepted.inbox_id is None
    task = table_rows(engine, tables.tasks)[0]
    assert task["kind"] == "fetch_url" and "1042" in task["payload"]

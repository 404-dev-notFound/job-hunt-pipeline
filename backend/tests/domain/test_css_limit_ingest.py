"""A posting whose style sheet is too large to check is skipped with a logged reason; none of its text is stored."""
import pytest
from contracts import tables
from sqlalchemy import func, select

from jhp.security.css_hidden import MAX_RULES

HTML = "<style>" + "".join(f".c{i}{{color:#111}}" for i in range(MAX_RULES)) + ".x{display:none}</style><p>Role.</p><p class=x>PRIVATE-PAYLOAD</p>"


@pytest.mark.parametrize("text", ["", "Role. PRIVATE-PAYLOAD"])
def test_an_uncheckable_page_is_skipped_with_a_logged_reason(service, engine, repo, make_posting, caplog, text):
    result = service.ingest(make_posting(description_text=text, description_html_raw=HTML))
    assert (result.status, result.job_id, result.reasons) == ("rejected", None, ["css_over_limit"])
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(tables.postings)).scalar_one() == 0
    assert repo.calls == [] and "css_over_limit" in caplog.text and "PRIVATE-PAYLOAD" not in caplog.text


def test_the_same_page_within_the_limit_is_ingested_without_its_hidden_text(service, engine, make_posting):
    html = HTML.replace(".c0{color:#111}", "")
    assert service.ingest(make_posting(description_text="", description_html_raw=html)).status == "new"
    with engine.connect() as conn:
        assert conn.execute(select(tables.postings.c.description_text)).scalar_one() == "Role."

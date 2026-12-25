"""Triage and evaluate see the confirmed facts, in the trusted blocks, and nothing the user has not confirmed."""
import json

import pytest
from contracts import tables
from jhp.scoring.service import NO_FACTS
from sqlalchemy import select

pytestmark = pytest.mark.anyio


def add_fact(engine, fid, kind, status="confirmed", **data):
    with engine.begin() as conn:
        conn.execute(tables.fact_base.insert().values(id=fid, kind=kind, status=status, data=json.dumps(data), provenance="user_typed"))


@pytest.mark.parametrize("method", ["triage", "evaluate"])
async def test_the_confirmed_facts_travel_in_a_trusted_block(scorer, router, ingest_job, engine, method):
    add_fact(engine, 60, "experience", role="AI Engineer", employer="Example Analytics", start="2026-06", end="2026-11")
    add_fact(engine, 61, "skill", status="unverified", name="COBOL")
    add_fact(engine, 62, "contact", name="Alex Example", email="alex@example.com")
    await getattr(scorer, method)(ingest_job())
    [request] = router.requests
    sheet = request.prefix_blocks[1]
    assert "[F60] experience: AI Engineer @ Example Analytics, Jun 2026 - Nov 2026 (6 months)" in sheet
    everything = " ".join([request.system, *request.prefix_blocks, request.untrusted_text])
    assert "COBOL" not in everything and "alex@example.com" not in everything
    assert "Example Analytics" not in request.untrusted_text and "Build and ship" not in sheet


async def test_without_confirmed_facts_the_model_is_told_so(scorer, router, ingest_job, engine):
    with engine.begin() as conn:
        conn.execute(tables.fact_base.delete())
    await scorer.evaluate(ingest_job())
    assert router.requests[0].prefix_blocks[1] == NO_FACTS


async def test_a_changed_fact_changes_the_input_hash(scorer, ingest_job, engine):
    job = ingest_job()
    await scorer.triage(job)
    add_fact(engine, 70, "skill", name="Terraform")
    await scorer.triage(job)
    with engine.connect() as conn:
        first, second = conn.execute(select(tables.job_scores.c.input_hash)).scalars().all()
    assert first and second and first != second

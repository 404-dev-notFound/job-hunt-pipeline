import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jhp.api.routers.scores import build_router

pytestmark = pytest.mark.anyio


@pytest.fixture
def client(engine):
    app = FastAPI()
    app.include_router(build_router(lambda: engine))
    return TestClient(app)


async def test_scores_newest_first_with_parsed_json(client, scorer, ingest_job):
    job = ingest_job()
    await scorer.triage(job)
    await scorer.evaluate(job)
    response = client.get(f"/api/jobs/{job}/scores")
    assert response.status_code == 200
    rows = response.json()
    assert [r["scorer"] for r in rows] == ["evaluate", "triage"]
    assert rows[0]["gates"]["location"]["verdict"] == "PASS" and rows[0]["weights"]["skills_match"] == 26.0
    assert rows[0]["rubric_version"] == "rubric_v1" and rows[1]["triage_5"] == 4.6


def test_job_without_scores_is_an_empty_list(client, ingest_job):
    assert client.get(f"/api/jobs/{ingest_job()}/scores").json() == []


@pytest.mark.parametrize(("path", "status"), [("/api/jobs/J-9999/scores", 404), ("/api/jobs/not-an-id/scores", 422),
                                             ("/api/jobs/J-1/scores", 422), ("/api/jobs/J-0001'%20OR%201=1/scores", 422)])
def test_unknown_and_malformed_ids(client, path, status):
    assert client.get(path).status_code == status


async def test_rows_are_contract_job_scores_without_the_server_side_columns(client, scorer, ingest_job):
    from contracts.models import JobScore

    job = ingest_job()
    await scorer.triage(job)
    await scorer.evaluate(job)
    rows = client.get(f"/api/jobs/{job}/scores").json()
    assert rows and all(JobScore.model_validate(row) for row in rows)
    assert not ({"input_hash", "run_step_id", "evaluation"} & set(rows[0]))

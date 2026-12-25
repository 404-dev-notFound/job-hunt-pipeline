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
    assert rows[0]["rubric_version"] == "rubric_v2" and rows[1]["triage_5"] == 4.6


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


async def test_evaluation_route_returns_the_stored_verified_evaluation(client, scorer, ingest_job, engine):
    from contracts.models import VerifiedEvaluation
    from sqlalchemy import text

    job = ingest_job()
    await scorer.triage(job)
    await scorer.evaluate(job)
    response = client.get(f"/api/jobs/{job}/evaluation")
    assert response.status_code == 200
    evaluation = VerifiedEvaluation.model_validate(response.json())
    assert len(evaluation.dimensions) == 5 and evaluation.rubric_version
    with engine.connect() as conn:
        stored = conn.execute(text("SELECT scorer, evaluation FROM job_scores ORDER BY id")).all()
    assert [row[0] for row in stored] == ["triage", "evaluate"]
    assert stored[0][1] is None and VerifiedEvaluation.model_validate_json(stored[1][1]) == evaluation


async def test_evaluation_route_serves_the_latest_evaluation(client, scorer, router, ingest_job):
    job = ingest_job()
    await scorer.evaluate(job)
    first = client.get(f"/api/jobs/{job}/evaluation").json()
    router.answers["contracts.models.Evaluation"] = {**router.answers["contracts.models.Evaluation"], "archetype": "Second pass"}
    await scorer.evaluate(job)
    second = client.get(f"/api/jobs/{job}/evaluation").json()
    assert first["archetype"] != "Second pass" and second["archetype"] == "Second pass"


async def test_evaluation_route_is_404_without_an_evaluation(client, scorer, ingest_job):
    job = ingest_job()
    assert client.get(f"/api/jobs/{job}/evaluation").status_code == 404
    await scorer.triage(job)  # a triage row carries no evaluation
    assert client.get(f"/api/jobs/{job}/evaluation").status_code == 404
    assert client.get("/api/jobs/J-9999/evaluation").status_code == 404


@pytest.mark.parametrize("path", ["/api/jobs/not-an-id/evaluation", "/api/jobs/J-1/evaluation",
                                  "/api/jobs/J-0001'%20OR%201=1/evaluation"])
def test_evaluation_route_rejects_malformed_ids(client, path):
    assert client.get(path).status_code == 422


async def test_evaluation_route_returns_posting_quotes_as_json_strings_only(client, scorer, router, ingest_job):
    marker = "<script>alert(1)</script> Python, PyTorch, SQL"
    answer = router.answers["contracts.models.Evaluation"]
    answer["dimensions"][0]["evidence"] = [{"quote": "Python, PyTorch, SQL", "source": "jd"}]
    answer["strengths"][0]["text"] = marker
    job = ingest_job()
    await scorer.evaluate(job)
    response = client.get(f"/api/jobs/{job}/evaluation")
    assert response.headers["content-type"].startswith("application/json")
    assert isinstance(response.json()["strengths"][0]["text"], str)


async def test_evaluation_route_sits_behind_the_access_token_guard(engine, tmp_path, scorer, ingest_job):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from jhp.api.guards import GuardMiddleware
    from jhp.core.config import load_config

    from tests.guarded_client import BASE, TEST_TOKEN, guarded_client

    config = load_config({"JHP_DATA_DIR": str(tmp_path / "d"), "JHP_SECRETS_DIR": str(tmp_path / "s"),
                          "JHP_WORKSPACE_DIR": str(tmp_path / "w"), "JHP_ENV": "test"})
    app = FastAPI()
    app.add_middleware(GuardMiddleware, config=config)
    app.include_router(build_router(lambda: engine))
    job = ingest_job()
    await scorer.evaluate(job)
    app.state.access_token = TEST_TOKEN
    bare = TestClient(app, base_url=BASE)
    assert bare.get(f"/api/jobs/{job}/evaluation").status_code in (401, 403)
    assert guarded_client(app).get(f"/api/jobs/{job}/evaluation").status_code == 200

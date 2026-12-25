"""profile table: single row, JSON columns, version bump on change, base CV set through the port."""
from __future__ import annotations

import pytest

from contracts import tables
from contracts.models import Profile, ProfileUpdate, SalaryExpectation
from contracts.ports import ProfileRepo
from jhp.onboarding.store import SqlProfileRepo, SqlTaskQueue
from contracts.models import TaskKind
from sqlalchemy import select


@pytest.fixture
def engine(tmp_path):
    return tables.create_test_engine(tmp_path / "app.sqlite")


def test_implements_the_profile_repo_port(engine):
    assert isinstance(SqlProfileRepo(engine), ProfileRepo)


def test_empty_database_returns_defaults_without_writing(engine):
    repo = SqlProfileRepo(engine)
    assert repo.get() == Profile()
    with engine.connect() as conn:
        assert conn.execute(select(tables.profile)).first() is None


def test_update_round_trips_every_field(engine):
    repo = SqlProfileRepo(engine)
    update = ProfileUpdate(
        template_id="data", headline="Analyst", summary="Short summary.", target_titles=["Data Analyst"],
        include_keywords=["sql"], exclude_keywords=["intern"], role_families=["data"], target_locations=["Dubai", "Remote"],
        work_modes=["remote", "hybrid"], visa="Needs sponsorship in Canada", languages=["en", "ar"],
        hard_filters={"max_years_required": 6, "exclude_internships": True, "regions": ["EMEA"]},
        excluded_companies=["Example Staffing Co"], min_score=3.5, max_prepare_per_run=3, max_score_per_run=7,
        salary_expectation=SalaryExpectation(min=3000, currency="USD", period="month"),
        rubric_weights={"skills_match": 0.5, "experience_level": 0.5}, max_cv_pages=3, cover_letters_enabled=True,
    )
    saved = repo.update(update)
    assert saved.version == 1  # the first write creates the row at version 1
    assert repo.get() == saved
    assert Profile.model_validate({**update.model_dump(), "version": saved.version}) == saved


def test_version_bumps_only_when_something_changed(engine):
    repo = SqlProfileRepo(engine)
    first = repo.update(ProfileUpdate(target_titles=["A"]))
    same = repo.update(ProfileUpdate(target_titles=["A"]))
    changed = repo.update(ProfileUpdate(target_titles=["A", "B"]))
    assert same.version == first.version
    assert changed.version == first.version + 1


def test_update_never_touches_base_cv_document(engine):
    repo = SqlProfileRepo(engine)
    repo.set_base_cv_document(41)
    repo.update(ProfileUpdate(headline="x"))
    assert repo.get().base_cv_document_id == 41


def test_set_base_cv_document_creates_row_and_keeps_fields(engine):
    repo = SqlProfileRepo(engine)
    repo.update(ProfileUpdate(headline="kept"))
    repo.set_base_cv_document(7)
    got = repo.get()
    assert got.base_cv_document_id == 7 and got.headline == "kept"


def test_single_row_only(engine):
    repo = SqlProfileRepo(engine)
    for n in range(3):
        repo.update(ProfileUpdate(headline=f"h{n}"))
    with engine.connect() as conn:
        assert len(conn.execute(select(tables.profile)).all()) == 1


def test_task_queue_inserts_only_kind_payload_created_at(engine):
    queue = SqlTaskQueue(engine)
    task_id = queue.enqueue(TaskKind.TEST_AI_KEY, {"provider": "anthropic"})
    with engine.connect() as conn:
        row = conn.execute(select(tables.tasks).where(tables.tasks.c.id == task_id)).mappings().one()
    assert row["kind"] == "test_ai_key" and row["status"] == "queued" and row["result"] is None
    assert row["payload"] == '{"provider": "anthropic"}'
    assert queue.status(task_id) == "queued" and queue.status(task_id + 1) is None
    assert row["created_at"].endswith("+00:00") or row["created_at"].endswith("Z")

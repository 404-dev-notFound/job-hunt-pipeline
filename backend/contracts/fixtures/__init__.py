"""Sample JSON for every contract model: synthetic data only (example.com hosts, invented names).

Other packages use these as fakes and test inputs:

    from contracts.fixtures import load_fixture
    posting = load_fixture("normalized_posting.json")   # -> models.NormalizedPosting
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from contracts import api_models, llm_outputs, models, ports

FIXTURES_DIR = Path(__file__).resolve().parent

FIXTURE_MODELS: dict[str, type[BaseModel]] = {
    "normalized_posting.json": models.NormalizedPosting,
    "inbox_payload.json": models.InboxPayload,  # NormalizedPosting.from_ingest(ingest_posting.json)
    "ingest_result.json": models.IngestResult,
    "triage_output.json": models.TriageOutput,
    "evaluation.json": models.Evaluation,
    "score_record.json": models.ScoreRecord,
    "tailored_cv.json": models.TailoredCV,
    "ai_settings.json": models.AiSettings,
    "settings.json": models.Settings,
    "secret_info.json": models.SecretInfo,
    "profile.json": models.Profile,
    "fact_card.json": models.FactCard,
    "job.json": models.Job,
    "run.json": models.Run,
    "run_step.json": models.RunStep,
    "task.json": models.Task,
    "usage_summary.json": models.UsageSummary,
    "scan_request.json": models.ScanRequest,
    "fetch_posting_response.json": models.FetchPostingResponse,
    "liveness_request.json": models.LivenessRequest,
    "liveness_response.json": models.LivenessResponse,
    "ingest_posting.json": models.IngestPosting,
    "ingest_event.json": models.IngestEvent,
    "ingest_response.json": models.IngestResponse,
    "render_request.json": models.RenderRequest,
    "render_result.json": models.RenderResult,
    "llm_request.json": ports.LLMRequest,
    "llm_result.json": ports.LLMResult,
    "parsed_cv.json": llm_outputs.ParsedCv,
    "proposed_template.json": llm_outputs.ProposedTemplate,
    "answers_draft.json": llm_outputs.AnswersDraft,
    "outreach_draft.json": llm_outputs.OutreachDraft,
    "cover_draft.json": llm_outputs.CoverDraft,
    "job_upsert.json": ports.JobUpsert,
    "contact_create.json": api_models.ContactCreate,
    "document_create.json": api_models.DocumentCreate,
}


def fixture_path(name: str) -> Path:
    path = (FIXTURES_DIR / name).resolve()
    if path != FIXTURES_DIR and path.parent != FIXTURES_DIR:
        raise ValueError(f"fixture name escapes the fixtures directory: {name!r}")
    return path


def load_fixture_json(name: str) -> dict[str, Any]:
    return json.loads(fixture_path(name).read_text(encoding="utf-8"))


def load_fixture(name: str) -> BaseModel:
    return FIXTURE_MODELS[name].model_validate(load_fixture_json(name))

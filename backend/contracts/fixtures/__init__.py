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
    "verified_evaluation.json": models.VerifiedEvaluation,
    "score_record.json": models.ScoreRecord,
    "job_score.json": models.JobScore,
    "tailored_cv.json": models.TailoredCV,
    "ai_settings.json": models.AiSettings,
    "settings.json": models.Settings,
    "secret_info.json": models.SecretInfo,
    "profile.json": models.Profile,
    "fact_card.json": models.FactCard,
    "job.json": models.Job,
    "run.json": models.Run,
    "run_step.json": models.RunStep,
    "run_summary.json": api_models.RunSummary,
    "run_detail.json": api_models.RunDetail,
    "run_network_host.json": api_models.RunNetworkHost,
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
    "contact.json": api_models.Contact,
    "status_event.json": api_models.StatusEvent,
    "follow_up.json": api_models.FollowUp,
    "follow_up_action.json": api_models.FollowUpAction,
    "follow_up_schedule.json": api_models.FollowUpSchedule,
    "job_activity.json": api_models.JobActivity,
    "document_info.json": api_models.DocumentInfo,
    "jobs_page.json": api_models.JobsPage,
    "time_info.json": api_models.TimeInfo,
    "version_info.json": api_models.VersionInfo,
    "network_log_entry.json": api_models.NetworkLogEntry,
    "job_type_template.json": api_models.JobTypeTemplate,
    "wizard_state.json": models.WizardState,
    "guard_report.json": models.GuardReport,
    "cv_diff.json": api_models.CvDiff,
    "base_cv_info.json": api_models.BaseCvInfo,
    "cv_upload_accepted.json": api_models.CvUploadAccepted,
    "confirm_all_result.json": api_models.ConfirmAllResult,
    "schedule.json": api_models.Schedule,
    "schedule_update.json": api_models.ScheduleUpdate,
    "source.json": api_models.Source,
    "job_board.json": api_models.JobBoard,
    "source_patch.json": api_models.SourcePatch,
    "source_patch_result.json": api_models.SourcePatchResult,
    "source_custom.json": api_models.SourceCustom,
    "add_source_url.json": api_models.AddSourceUrl,
    "source_health.json": api_models.SourceHealth,
    "alerts_config.json": api_models.AlertsConfig,
    "gmail_config.json": api_models.GmailConfig,
    "apollo_config.json": api_models.ApolloConfig,
    "tiers_config.json": api_models.TiersConfig,
    "integration_info.json": api_models.IntegrationInfo,
    "paste_request.json": api_models.PasteRequest,
    "paste_accepted.json": api_models.PasteAccepted,
    "import_result.json": api_models.ImportResult,
    "ingest_token_create.json": api_models.IngestTokenCreate,
    "ingest_token_info.json": api_models.IngestTokenInfo,
    "ingest_token_created.json": api_models.IngestTokenCreated,
    "sse_frame.json": api_models.SseFrame,
    "settings_update.json": models.SettingsUpdate,
    "profile_update.json": models.ProfileUpdate,
    "fact_patch.json": models.FactPatch,
    "health.json": models.Health,
    "task_ref.json": models.TaskRef,
    "run_create.json": models.RunCreate,
    "delete_everything.json": models.DeleteEverything,
    "secret_put.json": models.SecretPut,
    "job_patch.json": models.JobPatch,
    "cv_decisions.json": api_models.CvDecisions,
    "cv_decisions_update.json": api_models.CvDecisionsUpdate,
    "ingest_status.json": api_models.IngestStatus,
    "export_result.json": api_models.ExportResult,
    "apollo_search_request.json": api_models.ApolloSearchRequest,
    "apollo_search_result.json": api_models.ApolloSearchResult,
    "apollo_reveal_request.json": api_models.ApolloRevealRequest,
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

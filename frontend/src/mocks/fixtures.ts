// Typed access to the contract fixtures (backend/contracts/fixtures). Synthetic data only.
import type * as T from "@/api/generated/types";
import type { Evaluation } from "@/api/proposed";
import addSourceUrl from "../../../backend/contracts/fixtures/add_source_url.json";
import baseCv from "../../../backend/contracts/fixtures/base_cv_info.json";
import contact from "../../../backend/contracts/fixtures/contact.json";
import cvDiff from "../../../backend/contracts/fixtures/cv_diff.json";
import documentInfo from "../../../backend/contracts/fixtures/document_info.json";
import evaluation from "../../../backend/contracts/fixtures/verified_evaluation.json";
import factCard from "../../../backend/contracts/fixtures/fact_card.json";
import guardReport from "../../../backend/contracts/fixtures/guard_report.json";
import health from "../../../backend/contracts/fixtures/health.json";
import ingestTokenInfo from "../../../backend/contracts/fixtures/ingest_token_info.json";
import integrationInfo from "../../../backend/contracts/fixtures/integration_info.json";
import job from "../../../backend/contracts/fixtures/job.json";
import jobTemplate from "../../../backend/contracts/fixtures/job_type_template.json";
import networkLog from "../../../backend/contracts/fixtures/network_log_entry.json";
import profile from "../../../backend/contracts/fixtures/profile.json";
import runDetail from "../../../backend/contracts/fixtures/run_detail.json";
import runNetworkHost from "../../../backend/contracts/fixtures/run_network_host.json";
import runSummary from "../../../backend/contracts/fixtures/run_summary.json";
import run from "../../../backend/contracts/fixtures/run.json";
import schedule from "../../../backend/contracts/fixtures/schedule.json";
import jobScore from "../../../backend/contracts/fixtures/job_score.json";
import secretInfo from "../../../backend/contracts/fixtures/secret_info.json";
import settings from "../../../backend/contracts/fixtures/settings.json";
import source from "../../../backend/contracts/fixtures/source.json";
import sourceHealth from "../../../backend/contracts/fixtures/source_health.json";
import statusEvent from "../../../backend/contracts/fixtures/status_event.json";
import task from "../../../backend/contracts/fixtures/task.json";
import timeInfo from "../../../backend/contracts/fixtures/time_info.json";
import usage from "../../../backend/contracts/fixtures/usage_summary.json";
import versionInfo from "../../../backend/contracts/fixtures/version_info.json";
import wizardState from "../../../backend/contracts/fixtures/wizard_state.json";

export const fixtures = {
  addSourceUrl: addSourceUrl as T.AddSourceUrl,
  baseCv: baseCv as T.BaseCvInfo,
  contact: contact as T.Contact,
  cvDiff: cvDiff as T.CvDiff,
  document: documentInfo as T.DocumentInfo,
  evaluation: evaluation as Evaluation,
  fact: factCard as T.FactCard,
  guardReport: guardReport as T.GuardReport,
  health: health as T.Health,
  ingestToken: ingestTokenInfo as T.IngestTokenInfo,
  integration: integrationInfo as T.IntegrationInfo,
  job: job as T.Job,
  template: jobTemplate as T.JobTypeTemplate,
  networkLog: networkLog as T.NetworkLogEntry,
  profile: profile as T.Profile,
  run: run as T.Run,
  runSummary: runSummary as T.RunSummary,
  runDetail: runDetail as T.RunDetail,
  runNetworkHost: runNetworkHost as T.RunNetworkHost,
  schedule: schedule as T.Schedule,
  score: jobScore as T.JobScore,
  secret: secretInfo as T.SecretInfo,
  settings: settings as T.Settings,
  source: source as T.Source,
  sourceHealth: sourceHealth as T.SourceHealth,
  statusEvent: statusEvent as T.StatusEvent,
  task: task as T.Task,
  time: timeInfo as T.TimeInfo,
  usage: usage as T.UsageSummary,
  version: versionInfo as T.VersionInfo,
  wizard: wizardState as T.WizardState,
};

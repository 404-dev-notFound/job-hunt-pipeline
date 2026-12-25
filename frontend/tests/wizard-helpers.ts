import type { WizardState } from "@/api/generated/types";
import { PRIVACY_VERSION } from "@/features/wizard/privacy";
import { startFreshInstall } from "@/mocks/state";

/** Everything saved up to the last screen, so any screen can be opened directly. */
export function almostDone(patch: Record<string, unknown> = {}): void {
  const state = startFreshInstall();
  state.settings = { ...state.settings, privacy_ack_version: PRIVACY_VERSION, ai: { ...state.settings.ai, status: "ok" } };
  state.secrets = [{ name: "ai:anthropic", last4: "wxyz", status: "ok" }];
  state.facts = state.parsedFacts;
  state.baseCv = { bootstrap: false, document_id: 1, file_name: "cv.pdf", kind: "cv_upload", slots: 0, uploaded_at: "2026-12-09T09:00:00Z" };
  state.profile = { ...state.profile, template_id: "ai-ml", target_titles: ["Machine Learning Engineer"], target_locations: ["Dubai"], languages: ["English (C1)"] };
  const { provider, models, quality_opus, caps } = state.settings.ai!;
  state.wizard = {
    step: 9,
    completed_steps: [0, 1, 2, 3, 4, 5, 6, 7, 8],
    data: {
      privacy: { acknowledged: true, version: PRIVACY_VERSION }, ai: { provider, models, quality_opus, caps }, apollo: { skipped: true }, cv: { choice: "uploaded" },
      hunt: { template_id: "ai-ml" }, schedule: { slot_times: ["08:00"], tz: "UTC", catch_up_window_h: 12 }, sources: { disabled_seed_ids: [] }, gmail: { choice: "skipped" },
      boards: { choice: "skipped" }, ...patch,
    },
  } satisfies WizardState;
}

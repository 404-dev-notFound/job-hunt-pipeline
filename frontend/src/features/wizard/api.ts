import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { call } from "@/api/client";
import type * as T from "@/api/generated/types";
import { keys } from "@/api/hooks";
import { errorLocations, friendlyError } from "@/lib/friendly-error";
import { asBlock, completedSteps, furthestStep, savedBlocks, STEPS, type Block } from "./steps";

export const useWizardState = () => useQuery({ queryKey: keys.wizard, queryFn: ({ signal }) => call("get_api_wizard", { signal }) });
export const useProfile = () => useQuery({ queryKey: keys.profile, queryFn: ({ signal }) => call("get_api_profile", { signal }) });
export const useTemplates = () => useQuery({ queryKey: keys.templates, queryFn: ({ signal }) => call("get_api_templates", { signal }), staleTime: Infinity });
export const useIntegration = (name: T.IntegrationInfo["name"]) =>
  useQuery({ queryKey: keys.integration(name), queryFn: ({ signal }) => call("get_api_integrations_name", { path: { name }, signal }) });

export function useSaveProfile() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: T.ProfileUpdate) => call("put_api_profile", { body }),
    onSuccess: (profile) => client.setQueryData(keys.profile, profile),
  });
}

export interface WizardChange {
  /** Answers to save, by step key. */
  blocks: Record<string, Block>;
  /** Steps this change finishes. */
  complete?: number[];
  /** Steps this change re-opens. */
  reopen?: number[];
  /** Screen to resume on. */
  step: number;
}

const aiBlock = (ai: T.AiSettings): Block => ({ provider: ai.provider, models: ai.models, quality_opus: ai.quality_opus, caps: ai.caps });

/**
 * PUT /api/wizard applies every saved answer to the live settings again. Answers that the Settings screens can change are
 * therefore refreshed from the live settings first, so saving one step never undoes a later choice made there.
 */
function refreshed(saved: Record<string, Block>, settings: T.Settings, schedule: T.Schedule | null): Record<string, Block> {
  const out = { ...saved };
  if (out.ai && settings.ai) out.ai = aiBlock(settings.ai);
  if (out.apollo && settings.apollo) {
    out.apollo = { ...out.apollo, skipped: !settings.apollo.enabled, credits_per_run: settings.apollo.credits_per_run };
  }
  if (out.sources && settings.sources_tiers) {
    const { t2 = false, t3 = false, t4 = false } = settings.sources_tiers;
    const tiers = { t2, t3, t4 };
    // A tier that is on was switched on next to its warning, here or in Settings.
    out.sources = { ...out.sources, tiers, tos_acknowledged: Object.entries(tiers).filter(([, on]) => on).map(([tier]) => tier) };
  }
  if (schedule && out.schedule && out.enable) {
    out.schedule = { slot_times: schedule.slot_times, tz: schedule.tz ?? "UTC", catch_up_window_h: schedule.catch_up_window_h ?? 12 };
    out.enable = { enable_schedule: schedule.enabled ?? false };
  }
  return out;
}

export function useSaveWizard() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async ({ blocks, complete = [], reopen = [], step }: WizardChange) => {
      const [current, settings] = await Promise.all([call("get_api_wizard"), call("get_api_settings")]);
      const saved = savedBlocks(current);
      const schedule = saved.enable ? await call("get_api_schedule") : null;
      const kept = completedSteps(current, settings).filter((n) => !reopen.includes(n));
      const completed = [...new Set([...kept, ...complete])].sort((a, b) => a - b);
      const state = await call("put_api_wizard", {
        body: { step: Math.min(step, furthestStep(completed)), completed_steps: completed, data: { ...refreshed(saved, settings, schedule), ...blocks } },
      });
      // Both answers are needed before the screen changes: which steps are open depends on the live settings too.
      return { state, settings: await call("get_api_settings") };
    },
    onSuccess: ({ state, settings }) => {
      client.setQueryData(keys.settings, settings);
      client.setQueryData(keys.wizard, state);
      void client.invalidateQueries({ queryKey: keys.schedule });
    },
  });
}

/** Like friendlyError, but names the step the API complained about. */
export function wizardError(error: unknown): string {
  for (const loc of errorLocations(error)) {
    if (loc[0] === "completed_steps" && typeof loc[1] === "number" && STEPS[loc[1]]) return `Step ${loc[1] + 1}, ${STEPS[loc[1]]!.title}, needs another look before this can be saved.`;
    if (loc[0] === "step") return "Finish the earlier required steps first.";
  }
  return friendlyError(error);
}

/** Result of a finished task as a plain object. */
export const taskResult = (task: T.Task): Block => asBlock(task.result);

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, call } from "@/api/client";
import type * as T from "@/api/generated/types";
import { keys } from "@/api/hooks";
import { SERVER_REASONS } from "./steps";

export const wizardKeys = {
  wizard: ["wizard"] as const,
  profile: ["profile"] as const,
  templates: ["templates"] as const,
};

export const useWizardState = () => useQuery({ queryKey: wizardKeys.wizard, queryFn: ({ signal }) => call("get_api_wizard", { signal }) });
export const useProfile = () => useQuery({ queryKey: wizardKeys.profile, queryFn: ({ signal }) => call("get_api_profile", { signal }) });
export const useTemplates = () => useQuery({ queryKey: wizardKeys.templates, queryFn: ({ signal }) => call("get_api_templates", { signal }), staleTime: Infinity });

export function useSaveWizard() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: T.WizardState) => call("put_api_wizard", { body }),
    onSuccess: (state) => {
      client.setQueryData(wizardKeys.wizard, state);
      void client.invalidateQueries({ queryKey: keys.settings });
    },
  });
}

export function useSaveProfile() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: T.ProfileUpdate) => call("put_api_profile", { body }),
    onSuccess: (profile) => client.setQueryData(wizardKeys.profile, profile),
  });
}

/** A readable sentence for an API error: server-supplied 409 reasons and 422 field messages, never raw values. */
export function describeError(error: unknown): string {
  if (!(error instanceof ApiError)) return error instanceof Error ? error.message : "Something went wrong.";
  const detail = (error.detail as { detail?: unknown } | undefined)?.detail;
  if (error.status === 409 && detail && typeof detail === "object" && "reasons" in detail) {
    const reasons = (detail as { reasons: string[] }).reasons;
    return reasons.map((r) => SERVER_REASONS[r] ?? r).join(" ");
  }
  if (error.status === 422 && Array.isArray(detail)) {
    return detail.map((d: { loc?: unknown[]; msg?: string }) => `${(d.loc ?? []).slice(-1)[0] ?? "field"}: ${d.msg ?? "invalid"}`).join("; ");
  }
  return error.message;
}

export const asRecord = (value: unknown): Record<string, unknown> =>
  value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : {};

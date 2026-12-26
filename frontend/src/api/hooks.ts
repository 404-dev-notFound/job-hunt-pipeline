import { useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { call, TaskTimeoutError } from "./client";
import type * as T from "./generated/types";
import { getContacts, getEvaluation } from "./proposed";

export const keys = {
  jobs: ["jobs"] as const,
  job: (id: string) => ["job", id] as const,
  settings: ["settings"] as const,
  secrets: ["secrets"] as const,
  schedule: ["schedule"] as const,
  wizard: ["wizard"] as const,
  profile: ["profile"] as const,
  templates: ["templates"] as const,
  baseCv: ["cv-base"] as const,
  integration: (name: T.IntegrationInfo["name"]) => ["integration", name] as const,
  runs: ["runs"] as const,
  run: (id: number | null) => ["run", id] as const,
  usage: ["usage"] as const,
  sources: ["sources"] as const,
  sourceHealth: ["sources", "health"] as const,
  facts: ["facts"] as const,
  networkLog: ["network-log"] as const,
  tokens: ["ingest-tokens"] as const,
};

const MAX_JOB_PAGES = 5;
const PAGE_SIZE = 100;

export interface JobFilters {
  status?: T.Job["status"];
  min_score?: number;
  q?: string;
}

/** All jobs matching the filters (the API caps a page at 100; the board loads up to five pages). */
export function useJobs(filters: JobFilters = {}) {
  return useQuery({
    queryKey: [...keys.jobs, filters],
    queryFn: async ({ signal }) => {
      const items: T.Job[] = [];
      let total = 0;
      for (let page = 1; page <= MAX_JOB_PAGES; page += 1) {
        const result = await call("get_api_jobs", { query: { ...filters, page, limit: PAGE_SIZE }, signal });
        items.push(...result.items);
        total = result.total;
        if (items.length >= total) break;
      }
      return { items, total };
    },
  });
}

export const useJob = (id: string) =>
  useQuery({ queryKey: keys.job(id), queryFn: ({ signal }) => call("get_api_jobs_id", { path: { id }, signal }) });
export const useJobDocuments = (id: string) =>
  useQuery({ queryKey: ["job", id, "documents"], queryFn: ({ signal }) => call("get_api_jobs_id_documents", { path: { id }, signal }) });
export const useJobEvents = (id: string) =>
  useQuery({ queryKey: ["job", id, "events"], queryFn: ({ signal }) => call("get_api_jobs_id_events", { path: { id }, signal }) });
export const useJobScores = (id: string) =>
  useQuery({ queryKey: ["job", id, "scores"], queryFn: ({ signal }) => call("get_api_jobs_id_scores", { path: { id }, signal }) });
export const useGuardReport = (id: string) =>
  useQuery({ queryKey: ["job", id, "guard"], enabled: id !== "", queryFn: ({ signal }) => call("get_api_jobs_id_guard_report", { path: { id }, signal }) });
export const useCvDiff = (id: string | undefined) =>
  useQuery({
    queryKey: ["job", id, "cv-diff"],
    enabled: Boolean(id),
    queryFn: ({ signal }) => call("get_api_jobs_id_cv_diff", { path: { id: id ?? "" }, signal }),
  });
export const useEvaluation = (id: string) => useQuery({ queryKey: ["job", id, "evaluation"], queryFn: () => getEvaluation(id) });
export const useContacts = (id: string) => useQuery({ queryKey: ["job", id, "contacts"], queryFn: () => getContacts(id) });

export const useSettings = () => useQuery({ queryKey: keys.settings, queryFn: ({ signal }) => call("get_api_settings", { signal }) });
export const useSecrets = () => useQuery({ queryKey: keys.secrets, queryFn: ({ signal }) => call("get_api_secrets", { signal }) });
export const useSchedule = () => useQuery({ queryKey: keys.schedule, queryFn: ({ signal }) => call("get_api_schedule", { signal }) });
const LIVE_MS = 2_000;
const isActive = (run: Pick<T.Run, "status">): boolean => run.status === "queued" || run.status === "running";

/** The newest runs; asked again every few seconds while one of them is queued or running. */
export const useRunList = (limit: number) =>
  useQuery({
    queryKey: [...keys.runs, limit],
    queryFn: ({ signal }) => call("get_api_runs", { query: { limit }, signal }),
    refetchInterval: ({ state }) => (state.data?.some(isActive) ? LIVE_MS : false),
    placeholderData: (previous) => previous,
  });
export const useRuns = () => useRunList(20);
export const useRun = (id: number | null) =>
  useQuery({
    queryKey: keys.run(id),
    enabled: id !== null,
    queryFn: ({ signal }) => call("get_api_runs_id", { path: { id: id ?? 0 }, signal }),
    refetchInterval: ({ state }) => (state.data?.active ? LIVE_MS : false),
  });
export const useRunNetwork = (id: number) => useQuery({ queryKey: [...keys.run(id), "network"], queryFn: ({ signal }) => call("get_api_runs_id_network", { path: { id }, signal }) });
export const useUsage = () => useQuery({ queryKey: keys.usage, queryFn: ({ signal }) => call("get_api_usage", { signal }) });
export const useSources = () => useQuery({ queryKey: keys.sources, queryFn: ({ signal }) => call("get_api_sources", { signal }) });
export const useSourceHealth = () => useQuery({ queryKey: keys.sourceHealth, queryFn: ({ signal }) => call("get_api_sources_health", { signal }) });
export const useFacts = () => useQuery({ queryKey: keys.facts, queryFn: ({ signal }) => call("get_api_facts", { signal }) });
export const useBaseCv = () => useQuery({ queryKey: keys.baseCv, queryFn: ({ signal }) => call("get_api_cv_base", { signal }), retry: false });
export const useNetworkLog = () => useQuery({ queryKey: keys.networkLog, queryFn: ({ signal }) => call("get_api_network_log", { query: { limit: 200, outside_runs: true }, signal }) });
export const useIngestTokens = () => useQuery({ queryKey: keys.tokens, queryFn: ({ signal }) => call("get_api_ingest_tokens", { signal }) });

const invalidate = (client: QueryClient, ...queryKeys: ReadonlyArray<readonly unknown[]>) =>
  Promise.all(queryKeys.map((queryKey) => client.invalidateQueries({ queryKey })));

/** Moves a job to a user-owned status with an optimistic update; rolls back on error. */
export function usePatchJob() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, patch }: { id: string; patch: T.JobPatch }) => call("patch_api_jobs_id", { path: { id }, body: patch }),
    onMutate: async ({ id, patch }) => {
      await client.cancelQueries({ queryKey: keys.jobs });
      const snapshots = client.getQueriesData<{ items: T.Job[]; total: number }>({ queryKey: keys.jobs });
      for (const [queryKey, data] of snapshots) {
        if (!data) continue;
        client.setQueryData(queryKey, { ...data, items: data.items.map((j) => (j.job_id === id ? ({ ...j, ...patch } as T.Job) : j)) });
      }
      return { snapshots };
    },
    onError: (_error, _vars, context) => {
      for (const [queryKey, data] of context?.snapshots ?? []) client.setQueryData(queryKey, data);
    },
    onSettled: (_data, _error, { id }) => invalidate(client, keys.jobs, keys.job(id)),
  });
}

export function useMarkReviewed() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => call("post_api_jobs_id_reviewed", { path: { id } }),
    onSuccess: (_job, id) => invalidate(client, keys.jobs, keys.job(id)),
  });
}

export function useRunNow() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (dryRun: boolean) => call("post_api_runs", { body: { dry_run: dryRun } }),
    onSuccess: () => invalidate(client, keys.runs),
  });
}

export function useSaveSettings() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: T.SettingsUpdate) => call("put_api_settings", { body }),
    onSuccess: (settings) => client.setQueryData(keys.settings, settings),
  });
}

export function useSaveSchedule() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: T.ScheduleUpdate) => call("put_api_schedule", { body }),
    onSuccess: (schedule) => client.setQueryData(keys.schedule, schedule),
  });
}

/**
 * Saves a key. React Query keeps a mutation's variables for as long as the mutation exists, so the mutation is dropped at once
 * (gcTime: 0) and the hook is reset when the save ends, success or not: the key must not stay in page memory after it is saved.
 */
export function usePutSecret() {
  const client = useQueryClient();
  const mutation = useMutation({
    mutationFn: ({ name, value }: { name: T.SecretInfo["name"]; value: string }) => call("put_api_secrets_name", { path: { name }, body: { value } }),
    onSuccess: () => invalidate(client, keys.secrets, keys.settings),
    gcTime: 0,
  });
  const { mutateAsync, reset } = mutation;
  const putSecret = useCallback(
    async (variables: { name: T.SecretInfo["name"]; value: string }) => {
      try {
        return await mutateAsync(variables);
      } finally {
        reset();
      }
    },
    [mutateAsync, reset],
  );
  // Only the wrapped call is offered: mutate() would leave the variables behind.
  return { mutateAsync: putSecret, isPending: mutation.isPending };
}

export function useDeleteSecret() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (name: T.SecretInfo["name"]) => call("delete_api_secrets_name", { path: { name } }),
    onSuccess: () => invalidate(client, keys.secrets),
  });
}

export function usePatchSources() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: T.SourcePatch) => call("patch_api_sources", { body }),
    onSuccess: () => invalidate(client, keys.sources, keys.sourceHealth),
  });
}

export function usePatchFact() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, patch }: { id: number; patch: T.FactPatch }) => call("patch_api_facts_id", { path: { id }, body: patch }),
    onSuccess: () => invalidate(client, keys.facts),
  });
}

export function useConfirmAllFacts() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => call("post_api_facts_confirm_all"),
    onSuccess: () => invalidate(client, keys.facts),
  });
}

export function useAddContact(jobId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: T.ContactCreate) => call("post_api_jobs_id_contacts", { path: { id: jobId }, body }),
    onSuccess: () => invalidate(client, ["job", jobId, "contacts"]),
  });
}

export function useSetTiers() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (tiers: T.SourceTiers) => call("put_api_integrations_name", { path: { name: "tiers" }, body: { name: "tiers", ...tiers } }),
    onSuccess: () => invalidate(client, keys.settings),
  });
}

const POLL_MS = 500;
const DEFAULT_WAIT_MS = 15_000;

/** Polls a queued task until it finishes (key tests, CV parsing, export, delete-everything). */
export async function waitForTask(taskId: number, signal?: AbortSignal, waitMs = DEFAULT_WAIT_MS): Promise<T.Task> {
  for (let waited = 0; waited < waitMs; waited += POLL_MS) {
    const task = await call("get_api_tasks_id", { path: { id: taskId }, signal });
    if (task.status === "succeeded" || task.status === "failed") return task;
    await new Promise((resolve) => window.setTimeout(resolve, POLL_MS));
  }
  throw new TaskTimeoutError();
}

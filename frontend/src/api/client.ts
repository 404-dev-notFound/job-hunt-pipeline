import { markUnauthorized } from "./access";
import { operations, type OperationId, type OperationTypes } from "./generated/operations";

/** Every request carries this header; the API refuses unsafe requests without it (contract A8 guards). */
export const APP_HEADER = { "X-App": "1" } as const;

export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;
  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

/** A queued task did not finish while the UI was waiting; it may still finish later. */
export class TaskTimeoutError extends Error {
  constructor() {
    super("The task is taking longer than expected. Check the Runs screen.");
    this.name = "TaskTimeoutError";
  }
}

type NoUndefined<T> = Exclude<T, undefined>;
export interface CallArgs<K extends OperationId> {
  path?: NoUndefined<OperationTypes[K]["path"]>;
  query?: NoUndefined<OperationTypes[K]["query"]>;
  body?: NoUndefined<OperationTypes[K]["body"]>;
  signal?: AbortSignal;
}

function fillPath(template: string, params: Record<string, string | number> | undefined): string {
  return template.replace(/\{(\w+)\}/g, (_, key: string) => {
    const value = params?.[key];
    if (value === undefined) throw new Error(`missing path parameter ${key}`);
    return encodeURIComponent(String(value));
  });
}

function queryString(query: object | undefined): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query ?? {})) {
    if (value !== undefined && value !== null && value !== "") params.set(key, String(value));
  }
  const text = params.toString();
  return text ? `?${text}` : "";
}

/** URL of an operation, for links and downloads (the browser sends the cookies-free same-origin request). */
export function urlFor<K extends OperationId>(op: K, args: Pick<CallArgs<K>, "path" | "query"> = {}): string {
  const spec = operations[op];
  return fillPath(spec.path, args.path as Record<string, string | number> | undefined) + queryString(args.query);
}

async function errorFrom(response: Response): Promise<ApiError> {
  if (response.status === 401) markUnauthorized();
  let detail: unknown;
  try {
    detail = await response.json();
  } catch {
    detail = undefined;
  }
  const message = typeof (detail as { detail?: unknown } | undefined)?.detail === "string"
    ? String((detail as { detail: string }).detail)
    : `Request failed with status ${response.status}`;
  return new ApiError(response.status, message, detail);
}

export async function call<K extends OperationId>(op: K, args: CallArgs<K> = {}): Promise<OperationTypes[K]["response"]> {
  const spec = operations[op];
  const headers: Record<string, string> = { ...APP_HEADER, Accept: "application/json" };
  let body: BodyInit | undefined;
  if (spec.body === "json" && args.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(args.body);
  } else if (spec.body === "multipart" && args.body instanceof FormData) {
    body = args.body;
  } else if (spec.method !== "GET" && spec.body === "none") {
    headers["Content-Type"] = "application/json";
  }
  const response = await fetch(urlFor(op, args), {
    method: spec.method,
    headers,
    body,
    credentials: "same-origin",
    signal: args.signal,
  });
  if (!response.ok) throw await errorFrom(response);
  if (spec.kind !== "json" || response.status === 204) return undefined as OperationTypes[K]["response"];
  return (await response.json()) as OperationTypes[K]["response"];
}

/** Downloads are attachments; the UI reads them as text only, never as HTML. */
export async function fetchDocumentText(id: number, signal?: AbortSignal): Promise<string> {
  const response = await fetch(urlFor("get_api_documents_id_download", { path: { id } }), {
    headers: { ...APP_HEADER },
    credentials: "same-origin",
    signal,
  });
  if (!response.ok) throw await errorFrom(response);
  return response.text();
}

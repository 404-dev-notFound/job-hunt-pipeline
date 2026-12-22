// Access token session (WP1 guards). The one-time login link carries the token in the URL fragment:
//   http://127.0.0.1:8765/#access=<token>
// The fragment is never sent to the server. We POST it once to /api/session, which answers with an HttpOnly
// cookie, then remove it from the address bar. The token is never stored by the UI (no localStorage, no memory
// beyond this call); the browser sends the cookie on every same-origin request.
// Contract request: POST /api/session and DELETE /api/session are not in backend/contracts/openapi.json yet.
import { useSyncExternalStore } from "react";

const APP_HEADER = { "X-App": "1" } as const;
const FRAGMENT_KEY = "access";

let unauthorized = false;
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((l) => l());

/** Called by the API client on any 401: the session is missing, expired or revoked. */
export function markUnauthorized(): void {
  if (unauthorized) return;
  unauthorized = true;
  emit();
}
export function clearUnauthorized(): void {
  unauthorized = false;
  emit();
}
export function useUnauthorized(): boolean {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => unauthorized,
  );
}

/** Reads `#access=...` from the fragment. Returns null when absent. */
export function readAccessFragment(hash: string): string | null {
  const raw = hash.startsWith("#") ? hash.slice(1) : hash;
  const params = new URLSearchParams(raw.includes("=") && !raw.startsWith("/") ? raw : "");
  const token = params.get(FRAGMENT_KEY);
  return token && token.length >= 10 && token.length <= 200 ? token : null;
}

export type LoginResult = "none" | "ok" | "rejected" | "error";

/** Exchanges a fragment token (if any) for the session cookie and strips the fragment from the URL. */
export async function exchangeAccessFragment(): Promise<LoginResult> {
  const token = readAccessFragment(window.location.hash);
  if (!token) return "none";
  // Remove the token from the address bar and history first, whatever happens next.
  window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}#/`);
  try {
    const response = await fetch("/api/session", {
      method: "POST",
      headers: { ...APP_HEADER, "Content-Type": "application/json" },
      body: JSON.stringify({ token }),
      credentials: "same-origin",
    });
    if (response.status === 204 || response.ok) {
      clearUnauthorized();
      return "ok";
    }
    return response.status === 401 ? "rejected" : "error";
  } catch {
    return "error";
  }
}

export async function logout(): Promise<void> {
  await fetch("/api/session", { method: "DELETE", headers: { ...APP_HEADER, "Content-Type": "application/json" }, credentials: "same-origin" });
  markUnauthorized();
}

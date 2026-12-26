import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { cn } from "./utils";

export type ToastTone = "info" | "success" | "error";
/** An address in this app, as `#/path`: notifications are shown outside the router. */
export interface ToastLink {
  href: `#/${string}`;
  label: string;
}
interface Toast {
  id: number;
  tone: ToastTone;
  text: string;
  link?: ToastLink;
}
const TOAST_MS = 6000;
const LINK_TOAST_MS = 12_000; // time to reach the link

interface Announcer {
  /** Polite live-region message that is not shown visually (board moves, scan results). */
  announce: (text: string) => void;
  /** Visible toast, also announced through the live region (WCAG 4.1.3). */
  toast: (text: string, tone?: ToastTone, link?: ToastLink) => void;
}

const AnnouncerContext = createContext<Announcer | null>(null);

export function AnnouncerProvider({ children }: { children: ReactNode }) {
  const [message, setMessage] = useState("");
  const [toasts, setToasts] = useState<Toast[]>([]);
  const counter = useRef(0);
  const timers = useRef(new Set<number>());
  useEffect(() => {
    const pending = timers.current;
    return () => pending.forEach((id) => window.clearTimeout(id));
  }, []);
  /** setTimeout that is cancelled when the provider goes away. */
  const later = useCallback((run: () => void, ms: number) => {
    const id = window.setTimeout(() => {
      timers.current.delete(id);
      run();
    }, ms);
    timers.current.add(id);
  }, []);

  const announce = useCallback((text: string) => {
    // Clear first so repeating the same text is announced again.
    setMessage("");
    later(() => setMessage(text), 20);
  }, [later]);
  const toast = useCallback(
    (text: string, tone: ToastTone = "info", link?: ToastLink) => {
      counter.current += 1;
      const id = counter.current;
      setToasts((current) => [...current.slice(-2), { id, tone, text, link }]);
      announce(text);
      later(() => setToasts((current) => current.filter((t) => t.id !== id)), link ? LINK_TOAST_MS : TOAST_MS);
    },
    [announce, later],
  );
  const value = useMemo(() => ({ announce, toast }), [announce, toast]);

  return (
    <AnnouncerContext.Provider value={value}>
      {children}
      <div role="status" aria-live="polite" aria-atomic="true" className="sr-only" data-testid="live-region">
        {message}
      </div>
      <ul aria-label="Notifications" className="fixed right-4 bottom-4 z-50 flex w-80 max-w-[calc(100vw-2rem)] flex-col gap-2">
        {toasts.map((t) => (
          <li
            key={t.id}
            className={cn(
              "rounded-card border bg-surface px-3 py-2 text-sm shadow-pop",
              t.tone === "error" ? "border-danger text-danger" : t.tone === "success" ? "border-success text-success" : "border-border text-text",
            )}
          >
            {t.text}
            {t.link ? <a className="ml-2 font-medium underline" href={t.link.href}>{t.link.label}</a> : null}
          </li>
        ))}
      </ul>
    </AnnouncerContext.Provider>
  );
}

export function useAnnouncer(): Announcer {
  const value = useContext(AnnouncerContext);
  if (!value) throw new Error("useAnnouncer needs AnnouncerProvider");
  return value;
}

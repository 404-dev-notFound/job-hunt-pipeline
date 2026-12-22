import { createContext, useCallback, useContext, useMemo, useRef, useState, type ReactNode } from "react";
import { cn } from "./utils";

export type ToastTone = "info" | "success" | "error";
interface Toast {
  id: number;
  tone: ToastTone;
  text: string;
}
interface Announcer {
  /** Polite live-region message that is not shown visually (board moves, scan results). */
  announce: (text: string) => void;
  /** Visible toast, also announced through the live region (WCAG 4.1.3). */
  toast: (text: string, tone?: ToastTone) => void;
}

const AnnouncerContext = createContext<Announcer | null>(null);

export function AnnouncerProvider({ children }: { children: ReactNode }) {
  const [message, setMessage] = useState("");
  const [toasts, setToasts] = useState<Toast[]>([]);
  const counter = useRef(0);

  const announce = useCallback((text: string) => {
    // Clear first so repeating the same text is announced again.
    setMessage("");
    window.setTimeout(() => setMessage(text), 20);
  }, []);
  const toast = useCallback(
    (text: string, tone: ToastTone = "info") => {
      counter.current += 1;
      const id = counter.current;
      setToasts((current) => [...current.slice(-2), { id, tone, text }]);
      announce(text);
      window.setTimeout(() => setToasts((current) => current.filter((t) => t.id !== id)), 6000);
    },
    [announce],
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

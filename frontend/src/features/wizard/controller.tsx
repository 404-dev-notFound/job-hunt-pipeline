import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";
import { useNavigate } from "react-router";
import type * as T from "@/api/generated/types";
import { useAnnouncer } from "@/lib/announcer";
import { asRecord, describeError, useSaveWizard } from "./api";
import { LAST_STEP } from "./steps";

interface CommitOptions {
  /** Mark the step completed (default true). */
  complete?: boolean;
  /** Stay on the current screen instead of moving on. */
  stay?: boolean;
  next?: number;
}

export interface WizardController {
  state: T.WizardState;
  data: Record<string, unknown>;
  completed: number[];
  block: (key: string) => Record<string, unknown>;
  commit: (number: number, key: string, block: Record<string, unknown>, options?: CommitOptions) => Promise<boolean>;
  go: (number: number) => void;
  saving: boolean;
  error: string | null;
  setError: (message: string | null) => void;
}

const Ctx = createContext<WizardController | null>(null);

export function WizardProvider({ state, children }: { state: T.WizardState; children: ReactNode }) {
  const save = useSaveWizard();
  const navigate = useNavigate();
  const { announce } = useAnnouncer();
  const [error, setError] = useState<string | null>(null);
  const data = useMemo(() => asRecord(state.data), [state.data]);
  const completed = useMemo(() => state.completed_steps ?? [], [state.completed_steps]);

  const go = useCallback((number: number) => navigate(`/setup/${number}`), [navigate]);

  const commit = useCallback<WizardController["commit"]>(
    async (number, key, block, options = {}) => {
      const done = options.complete === false ? completed.filter((n) => n !== number) : [...new Set([...completed, number])].sort((a, b) => a - b);
      const next = options.stay ? number : (options.next ?? Math.min(number + 1, LAST_STEP));
      setError(null);
      try {
        await save.mutateAsync({ step: next, completed_steps: done, data: { ...data, [key]: block } });
        if (!options.stay) {
          announce(`Step ${number + 1} saved.`);
          go(next);
        }
        return true;
      } catch (e) {
        const message = describeError(e);
        setError(message);
        announce(message);
        return false;
      }
    },
    [announce, completed, data, go, save],
  );

  const value = useMemo<WizardController>(
    () => ({ state, data, completed, block: (key) => asRecord(data[key]), commit, go, saving: save.isPending, error, setError }),
    [state, data, completed, commit, go, save.isPending, error],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useWizard(): WizardController {
  const value = useContext(Ctx);
  if (!value) throw new Error("useWizard needs WizardProvider");
  return value;
}

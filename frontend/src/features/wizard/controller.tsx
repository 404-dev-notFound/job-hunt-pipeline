import { createContext, useCallback, useContext, useMemo, useRef, useState, type ReactNode, type RefObject } from "react";
import { useNavigate } from "react-router";
import type * as T from "@/api/generated/types";
import { useAnnouncer } from "@/lib/announcer";
import { useSaveWizard, wizardError, type BlockInput, type WizardChange } from "./api";
import { asBlock, isFinished, LAST_STEP, STEPS, type Block } from "./steps";

export interface WizardController {
  state: T.WizardState;
  settings: T.Settings;
  completed: readonly number[];
  /** The saved answers of one step ({} when nothing is saved). */
  block: (key: string) => Block;
  /** Saves without leaving the screen. Resolves to the new state, or null when it failed (the error is then shown). */
  save: (change: WizardChange) => Promise<T.WizardState | null>;
  /** Setup was finished before: screens save one change and go back to the overview. */
  editing: boolean;
  /** Saves one step as finished and opens the next one, or the overview when editing. */
  finish: (step: number, blocks: Record<string, BlockInput>) => Promise<boolean>;
  go: (step: number) => void;
  /** Back to the overview without saving. */
  leave: () => void;
  saving: boolean;
  error: string | null;
  setError: (message: string | null) => void;
  /** The screen shown last, so focus moves only when the screen really changes. */
  shownStep: RefObject<number | null>;
}

const WizardContext = createContext<WizardController | null>(null);

export function WizardProvider({ state, settings, completed, children }: { state: T.WizardState; settings: T.Settings; completed: readonly number[]; children: ReactNode }) {
  const { mutateAsync, isPending } = useSaveWizard();
  const navigate = useNavigate();
  const { announce, toast } = useAnnouncer();
  const editing = isFinished(state);
  const [error, setError] = useState<string | null>(null);
  const shownStep = useRef<number | null>(null);

  const go = useCallback(
    (step: number) => {
      setError(null);
      void navigate(`/setup/${step}`);
    },
    [navigate],
  );
  const leave = useCallback(() => {
    setError(null);
    void navigate("/setup");
  }, [navigate]);
  const save = useCallback(
    async (change: WizardChange) => {
      setError(null);
      try {
        return (await mutateAsync(change)).state;
      } catch (e) {
        setError(wizardError(e));
        return null;
      }
    },
    [mutateAsync],
  );
  const finish = useCallback(
    async (step: number, blocks: Record<string, BlockInput>) => {
      const next = Math.min(step + 1, LAST_STEP);
      if (!(await save({ blocks, complete: [step], step: next }))) return false;
      if (editing) {
        toast(`${STEPS[step]!.title}: saved.`, "success");
        leave();
        return true;
      }
      announce(`Step ${step + 1} saved.`);
      if (next !== step) go(next);
      return true;
    },
    [announce, editing, go, leave, save, toast],
  );

  const value = useMemo<WizardController>(
    () => ({ state, settings, completed, block: (key) => asBlock(state.data?.[key]), save, finish, editing, go, leave, saving: isPending, error, setError, shownStep }),
    [state, settings, completed, save, finish, editing, go, leave, isPending, error],
  );
  return <WizardContext.Provider value={value}>{children}</WizardContext.Provider>;
}

export function useWizard(): WizardController {
  const value = useContext(WizardContext);
  if (!value) throw new Error("useWizard needs WizardProvider");
  return value;
}

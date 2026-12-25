import { useQuery } from "@tanstack/react-query";
import { call } from "@/api/client";
import { keys } from "@/api/hooks";
import { useWizard } from "./controller";

export interface ScheduleAnswers {
  /** False while the live schedule is being read: screens must not start from a value that may be out of date. */
  ready: boolean;
  slot_times: string[] | undefined;
  tz: string | undefined;
  catch_up_window_h: number | undefined;
  /** Whether automatic runs are on. */
  enabled: boolean;
  /** True once the wizard has applied its schedule, so the live schedule is the truth. */
  applied: boolean;
}

/**
 * The schedule the screens start from. Saving "enable" in the wizard applies the saved times to the live schedule, and
 * from then on Settings may change them, so the live schedule is the truth. Before that the live one is only a default
 * and the answers saved in the wizard are the truth.
 */
export function useScheduleAnswers(): ScheduleAnswers {
  const { block } = useWizard();
  const applied = Object.keys(block("enable")).length > 0;
  const live = useQuery({ queryKey: keys.schedule, queryFn: ({ signal }) => call("get_api_schedule", { signal }), enabled: applied, refetchOnMount: "always" });
  const saved = block("schedule");
  if (applied && live.data) {
    // A cached copy is shown only after the fresh read finished.
    return { ready: !live.isFetching, slot_times: live.data.slot_times, tz: live.data.tz, catch_up_window_h: live.data.catch_up_window_h, enabled: live.data.enabled ?? false, applied };
  }
  return {
    ready: !applied || live.isError,
    slot_times: Array.isArray(saved.slot_times) ? (saved.slot_times as string[]) : undefined,
    tz: typeof saved.tz === "string" ? saved.tz : undefined,
    catch_up_window_h: typeof saved.catch_up_window_h === "number" ? saved.catch_up_window_h : undefined,
    // Unknown (the live schedule could not be read, or nothing is applied yet) counts as off: the safe side for paid runs.
    enabled: false,
    applied,
  };
}

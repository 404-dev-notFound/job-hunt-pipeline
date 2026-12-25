const HOUR_MS = 3_600_000;

/** When Google's daily limits start again (the next midnight in Los Angeles), as a time of day where the user is. */
export function pacificMidnight(now: Date = new Date(), timeZone?: string): string {
  const hourInLa = new Intl.DateTimeFormat("en-US", { timeZone: "America/Los_Angeles", hour: "numeric", hourCycle: "h23" });
  const next = new Date(Math.ceil(now.getTime() / HOUR_MS) * HOUR_MS);
  while (Number(hourInLa.format(next)) !== 0) next.setTime(next.getTime() + HOUR_MS);
  return new Intl.DateTimeFormat("en-GB", { timeZone, hour: "2-digit", minute: "2-digit" }).format(next);
}

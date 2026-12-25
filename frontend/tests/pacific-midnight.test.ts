import { describe, expect, it } from "vitest";
import { pacificMidnight } from "@/lib/pacific-midnight";

describe("pacificMidnight", () => {
  it.each([
    ["2026-12-25T20:00:00Z", "UTC", "08:00"],
    ["2026-12-25T20:00:00Z", "Asia/Kolkata", "13:30"],
    ["2026-07-01T20:00:00Z", "UTC", "07:00"],
    ["2026-12-25T07:59:00Z", "UTC", "08:00"],
  ])("from %s in %s it is %s", (now, zone, expected) => {
    expect(pacificMidnight(new Date(now), zone)).toBe(expected);
  });
});

import type { Source } from "@/api/generated/types";

/** Y Combinator's public remote jobs pages: a scanner provider that ships with the app but is not in the seed list. */
export const YC_PROVIDER = "yc-jobs";
const HOME_REGION = "uae";
const REGION_NAMES: Record<string, string> = { uae: "United Arab Emirates" };

export interface RegionGroup {
  region: string;
  name: string;
  sources: Source[];
}

/** Employers the scanner can read. The rest have no reader yet, or were unreachable when the list was checked. */
export const canScan = (s: Source): boolean => Boolean(s.provider) && !s.retired;
const worthEnabling = (s: Source): boolean => canScan(s) && (!s.scrape_status || ["reachable", "empty", "partial", "unverified_zero"].includes(s.scrape_status));

/** Shipped employers by region, the UAE first. */
export function regionGroups(sources: readonly Source[]): RegionGroup[] {
  const regions = new Map<string, Source[]>();
  for (const source of sources) {
    if (source.scope === "custom" || source.retired) continue;
    const region = source.region ?? "other";
    regions.set(region, [...(regions.get(region) ?? []), source]);
  }
  return [...regions.entries()]
    .map(([region, list]) => ({ region, name: REGION_NAMES[region] ?? (region === "other" ? "Other places" : region.toUpperCase()), sources: list }))
    .sort((a, b) => Number(b.region === HOME_REGION) - Number(a.region === HOME_REGION) || a.name.localeCompare(b.name));
}

/** The ids a region switch changes: off means all that are on, on means all that are known to work. */
export const idsToSwitch = (group: RegionGroup, on: boolean): number[] =>
  group.sources.filter((s) => (on ? !s.enabled && worthEnabling(s) : s.enabled)).map((s) => s.id);

/** Why a careers page address cannot be used, or null when it can. The API and the scanner check it again. */
export function urlProblem(text: string): string | null {
  const value = text.trim();
  if (!value) return "Enter the address of a careers page.";
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    return "This is not a full web address. Copy it from the browser's address bar, starting with https.";
  }
  if (url.protocol !== "https:") return "The address must start with https.";
  if (url.username || url.password) return "The address must not contain a user name or password.";
  if (value.length > 2048) return "The address is too long.";
  if (!url.hostname.includes(".") || /^[\d.]+$/.test(url.hostname) || url.hostname.startsWith("[") || url.hostname.endsWith(".local")) return "Use a public website, not an address on your own network.";
  return null;
}

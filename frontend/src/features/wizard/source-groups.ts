/** Y Combinator's public remote jobs pages: a scanner provider that ships with the app but is not in the seed list. */
export const YC_PROVIDER = "yc-jobs";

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

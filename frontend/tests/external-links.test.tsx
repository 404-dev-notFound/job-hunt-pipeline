import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, resolve } from "node:path";
import { screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { getMockState } from "@/mocks/state";
import { renderApp } from "./helpers";
import { almostDone } from "./wizard-helpers";

/** A link that opens a new tab hands that page `window.opener` and the address of this one unless it says otherwise. */
function expectSafeNewTabLinks(): number {
  const links = [...document.querySelectorAll<HTMLAnchorElement>('a[target="_blank"]')];
  for (const link of links) {
    const rel = (link.getAttribute("rel") ?? "").split(/\s+/);
    expect(rel, link.outerHTML).toEqual(expect.arrayContaining(["noopener", "noreferrer"]));
  }
  return links.length;
}

const SCREENS = ["/", "/jobs", "/jobs/J-0042", "/cv", "/insights", "/settings", ...Array.from({ length: 10 }, (_, step) => `/setup/${step}`)];

describe("links that open a new tab", () => {
  it.each(SCREENS)("%s only has links with rel noopener noreferrer", async (path) => {
    if (path.startsWith("/setup")) almostDone();
    renderApp(path);
    await waitFor(() => expect(document.querySelector("h1, h2")).not.toBeNull());
    await waitFor(() => expect(document.querySelector(".animate-pulse")).toBeNull());
    expectSafeNewTabLinks();
  }, 30_000);

  it("is not vacuous: the job page does open the posting in a new tab", async () => {
    renderApp("/jobs/J-0042");
    await screen.findByRole("link", { name: /Open posting/ });
    expect(getMockState().jobs.find((j) => j.job_id === "J-0042")?.url).toMatch(/^https:/);
    expect(expectSafeNewTabLinks()).toBeGreaterThan(0);
  });

  it("is checked in the source too: every anchor with a target carries rel noopener noreferrer", () => {
    const root = resolve(__dirname, "../src");
    const files = (dir: string): string[] => readdirSync(dir).flatMap((name) => (statSync(join(dir, name)).isDirectory() ? files(join(dir, name)) : /\.tsx$/.test(name) ? [join(dir, name)] : []));
    for (const file of files(root)) {
      const text = readFileSync(file, "utf8");
      for (const tag of text.match(/<a\b[^>]*\btarget=[^>]*>/g) ?? []) expect(tag, file).toMatch(/rel="[^"]*noopener[^"]*noreferrer[^"]*"|rel="[^"]*noreferrer[^"]*noopener[^"]*"/);
      expect(text, file).not.toMatch(/window\.open\(/);
    }
  });
});

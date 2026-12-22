import { render } from "@testing-library/react";
import axe from "axe-core";
import { createMemoryRouter } from "react-router";
import { expect } from "vitest";
import { App, routes } from "@/App";

export function renderApp(path = "/") {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  return { router, ...render(<App router={router as never} />) };
}

/** axe-core on the rendered tree. Colour contrast is checked from the tokens (tests/tokens.test.ts): jsdom has no layout engine. */
export async function expectNoA11yViolations(container: Element): Promise<void> {
  const results = await axe.run(container as HTMLElement, {
    rules: { "color-contrast": { enabled: false }, region: { enabled: false } },
  });
  const summary = results.violations.map((v) => `${v.id}: ${v.help} (${v.nodes.map((n) => n.target.join(" ")).join("; ")})`);
  expect(summary).toEqual([]);
}

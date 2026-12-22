import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { getMockState } from "@/mocks/state";
import { expectNoA11yViolations, renderApp } from "./helpers";

describe("Today", () => {
  it("shows the next best action from the highest scored job waiting for review", async () => {
    renderApp("/");
    expect(await screen.findByRole("heading", { name: "Next best action" })).toBeInTheDocument();
    expect(screen.getByText(/Nothing is sent until you send it yourself/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Review the prepared documents/ })).toHaveAttribute("href", expect.stringMatching(/jobs\/J-\d+/));
  });

  it("has no accessibility violations", async () => {
    const { container } = renderApp("/");
    await screen.findByRole("heading", { name: "Next best action" });
    await expectNoA11yViolations(container);
  });

  it("sends the X-App header on every API request", async () => {
    renderApp("/");
    await screen.findByRole("heading", { name: "Next best action" });
    const calls = getMockState().requests.filter((r) => r.path.startsWith("/api/"));
    expect(calls.length).toBeGreaterThan(0);
    for (const call of calls) expect(call.headers["x-app"]).toBe("1");
  });

  it("queues a scan from Run scan now and announces it", async () => {
    renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: /Run scan now/ }));
    await waitFor(() => expect(getMockState().runs[0]?.status).toBe("queued"));
    expect((await screen.findAllByText("Scan queued.")).length).toBeGreaterThan(0);
  });
});

import { screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { expect, it } from "vitest";
import { server } from "@/mocks/server";
import { renderApp } from "./helpers";

it("names the facts left out to fit one page", async () => {
  server.use(http.get("/api/jobs/:id/guard-report", () => HttpResponse.json({
    ok: false, base_used: true, fallbacks: 0, pages: 1,
    checks: [{ code: "left_out_to_fit", severity: "warn", message: "left out to fit one page: facts #12, #13", slot_id: null }],
  })));
  renderApp("/cv?job=J-0043");
  expect(await screen.findByText("left out to fit one page: facts #12, #13.")).toBeInTheDocument();
});

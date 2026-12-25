import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";
import type { Evaluation } from "@/api/proposed";
import { FitPanel } from "@/features/job-detail/FitPanel";
import { fixtures } from "@/mocks/fixtures";

const show = (evaluation: Evaluation) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <FitPanel job={fixtures.job} score={undefined} evaluation={evaluation} evaluationMissing={false} />
    </QueryClientProvider>,
  );

describe("Fit panel", () => {
  it("shows what code checked: the years with the quote, and what no confirmed fact supports", () => {
    show(fixtures.evaluation);
    expect(screen.getByText("Experience")).toBeInTheDocument();
    expect(screen.getByText(/the confirmed facts show 1.5/)).toBeInTheDocument();
    expect(screen.getByText("Not in your confirmed facts")).toBeInTheDocument();
    expect(screen.queryByText("Gap")).not.toBeInTheDocument();
  });

  it("still shows an evaluation stored before these checks, and says so when no strength is supported", () => {
    show({ ...fixtures.evaluation, gates: { ...fixtures.evaluation.gates, experience: null, education: null }, strengths: [], verification: null });
    expect(screen.queryByText("Experience")).not.toBeInTheDocument();
    expect(screen.getByText("Work authorisation")).toBeInTheDocument();
    expect(screen.getByText("None that your confirmed facts support.")).toBeInTheDocument();
  });
});

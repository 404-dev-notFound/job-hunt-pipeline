import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import type { ReactNode } from "react";
import { describe, expect, it } from "vitest";
import { usePutSecret } from "@/api/hooks";
import { server } from "@/mocks/server";

const KEY = "sk-ant-synthetic-key-2222-abcd";

function setup() {
  const client = new QueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  const hook = renderHook(() => usePutSecret(), { wrapper });
  /** Everything React Query remembers about mutations, as one string. */
  const remembered = () => JSON.stringify(client.getMutationCache().getAll().map((m) => ({ state: m.state, options: m.options.mutationKey })));
  return { client, hook, remembered };
}

describe("an API key does not stay in page memory after it is saved", () => {
  it("leaves no variables in the mutation cache or the hook after a successful save", async () => {
    const { hook, remembered } = setup();
    await act(() => hook.result.current.mutateAsync({ name: "ai:anthropic", value: KEY }));
    await waitFor(() => expect(countOf(remembered())).toBe(0));
    expect(remembered()).not.toContain(KEY);
    expect(hook.result.current.variables).toBeUndefined();
    expect(JSON.stringify(hook.result.current)).not.toContain(KEY);
  });

  it("leaves no variables behind after a failed save either", async () => {
    server.use(http.put("/api/secrets/:name", () => HttpResponse.json({ detail: "nope" }, { status: 422 })));
    const { hook, remembered } = setup();
    await act(async () => {
      await expect(hook.result.current.mutateAsync({ name: "ai:anthropic", value: KEY })).rejects.toBeDefined();
    });
    await waitFor(() => expect(countOf(remembered())).toBe(0));
    expect(remembered()).not.toContain(KEY);
    expect(hook.result.current.variables).toBeUndefined();
  });
});

const countOf = (json: string): number => (JSON.parse(json) as unknown[]).length;

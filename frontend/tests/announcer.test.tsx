import { render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { AnnouncerProvider, useAnnouncer } from "@/lib/announcer";

it("cancels its timers when it goes away", () => {
  vi.useFakeTimers();
  try {
    const Child = () => {
      const { toast } = useAnnouncer();
      return <button type="button" onClick={() => toast("Saved.")}>go</button>;
    };
    const { unmount } = render(<AnnouncerProvider><Child /></AnnouncerProvider>);
    const before = vi.getTimerCount();
    screen.getByRole("button").click();
    expect(vi.getTimerCount()).toBeGreaterThan(before);
    unmount();
    expect(vi.getTimerCount()).toBeLessThanOrEqual(before);
  } finally {
    vi.useRealTimers();
  }
});

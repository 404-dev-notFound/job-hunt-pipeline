import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

const css = readFileSync(resolve(__dirname, "../src/styles/index.css"), "utf8");

function block(selector: RegExp): Record<string, string> {
  const match = css.match(selector);
  if (!match) throw new Error(`block not found: ${selector}`);
  return Object.fromEntries([...match[1]!.matchAll(/--([\w-]+):\s*([^;]+);/g)].map((m) => [m[1]!, m[2]!.trim()]));
}
const light = block(/:root\s*\{([^}]*--bg:[^}]*)\}/);
const dark = block(/\.dark\s*\{([^}]*)\}/);

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!;
}
function ratio(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi! + 0.05) / (lo! + 0.05);
}

describe.each([["light", light], ["dark", dark]] as const)("%s palette contrast (WCAG 2.2 AA)", (_name, t) => {
  const text = (fg: string, bg: string) => ratio(t[fg]!, t[bg]!);
  it("keeps body and secondary text at 4.5:1 or more", () => {
    expect(text("text", "bg")).toBeGreaterThanOrEqual(4.5);
    expect(text("text-secondary", "surface")).toBeGreaterThanOrEqual(4.5);
    expect(text("text-muted", "bg")).toBeGreaterThanOrEqual(4.5);
    expect(text("text-muted", "surface-2")).toBeGreaterThanOrEqual(4.5);
  });
  it("keeps the accent usable as text and as a button", () => {
    expect(text("accent", "surface")).toBeGreaterThanOrEqual(4.5);
    expect(text("on-accent", "accent")).toBeGreaterThanOrEqual(4.5);
    expect(text("accent-text", "accent-subtle")).toBeGreaterThanOrEqual(4.5);
  });
  it("keeps status colours readable on their tinted backgrounds", () => {
    for (const status of ["success", "warning", "danger"]) expect(text(status, `${status}-bg`)).toBeGreaterThanOrEqual(4.5);
  });
  it("keeps chart series at 3:1 against the surface", () => {
    for (const n of [1, 2, 3, 4, 5]) expect(text(`chart-${n}`, "surface")).toBeGreaterThanOrEqual(3);
  });
});

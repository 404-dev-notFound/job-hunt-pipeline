import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, resolve } from "node:path";
import { describe, expect, it } from "vitest";

const SRC = resolve(__dirname, "../src");
function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? sources(path) : /\.(tsx?|css|html)$/.test(name) ? [path] : [];
  });
}
// Mock handlers and charts vendored from upstream are scanned too, except where noted below.
const files = sources(SRC);

// The privacy notice has to say this sentence, so exactly this sentence, in exactly that file, is not a finding.
const NOTICE = "there is no telemetry, no analytics and no crash reporting";
const NOTICE_FILE = join(SRC, "features", "wizard", "privacy.ts");

describe("CSP and privacy guards (source level)", () => {
  it("never uses dangerouslySetInnerHTML, eval or new Function", () => {
    for (const file of files) {
      const text = readFileSync(file, "utf8");
      expect(text, file).not.toMatch(/dangerouslySetInnerHTML|\beval\(|new Function\(/);
    }
  });

  it("has no inline script or style in index.html and loads only its own module", () => {
    const html = readFileSync(resolve(__dirname, "../index.html"), "utf8");
    expect(html).not.toMatch(/<script(?![^>]*\bsrc=)/);
    expect(html).not.toMatch(/<style|\sstyle=|https?:\/\//);
  });

  it("references no external fonts, CDNs or analytics in application source", () => {
    for (const file of files.filter((f) => !f.includes("components\\charts") && !f.includes("components/charts"))) {
      const source = readFileSync(file, "utf8");
      const text = (file === NOTICE_FILE ? source.replace(NOTICE, "") : source).replace(/\/\/ .*$/gm, "");
      expect(text, file).not.toMatch(/fonts\.googleapis|fonts\.gstatic|cdn\.|googletagmanager|analytics|sentry|segment\.io/i);
      expect(text, file).not.toMatch(/@import url\(["']?https?:/);
    }
  });

  it("locks page scrolling and hides the select list's scrollbar from the stylesheet (inline <style> is blocked)", () => {
    const css = readFileSync(join(SRC, "styles", "index.css"), "utf8");
    expect(css).toMatch(/body\[data-scroll-locked\]\s*\{[^}]*overflow:\s*hidden/);
    expect(css).toMatch(/\[data-radix-select-viewport\]\s*\{[^}]*scrollbar-width:\s*none/);
  });

  it("fetches only relative API paths", () => {
    for (const file of files.filter((f) => /api[\\/](client|proposed)\.ts$/.test(f))) {
      expect(readFileSync(file, "utf8"), file).not.toMatch(/fetch\(\s*["'`]https?:/);
    }
  });
});

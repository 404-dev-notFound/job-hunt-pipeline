import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vitest/config";

// `vite --mode mock` serves the app against MSW handlers built from backend/contracts/fixtures.
// The service worker script lives in mock-public/ so production builds never ship it.
export default defineConfig(({ mode }) => ({
  plugins: [react(), tailwindcss()],
  publicDir: mode === "mock" ? "mock-public" : false,
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  server: { host: "127.0.0.1", fs: { allow: [".."] } },
  build: {
    outDir: "dist",
    emptyOutDir: true,
    sourcemap: false,
    // Licence texts of every bundled package: dist/.vite/license.md. It ships in the image; the api never serves dotfiles.
    license: true,
    // Fonts are emitted as files, never inlined as data: URLs, so the CSP needs no font-src data:.
    assetsInlineLimit: 0,
  },
  test: {
    environment: "jsdom",
    globals: false,
    setupFiles: ["./tests/setup.ts"],
    include: ["tests/**/*.test.{ts,tsx}"],
    css: false,
    environmentOptions: { jsdom: { url: "http://127.0.0.1:8765/" } },
    testTimeout: 15000,
  },
}));

import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vitest/config";

// `vite --mode mock` serves the app against MSW handlers built from backend/contracts/fixtures.
// The service worker script lives in mock-public/ so production builds never ship it.
export default defineConfig(({ mode }) => ({
  plugins: [react(), tailwindcss()],
  publicDir: mode === "mock" ? "mock-public" : false,
  resolve: {
    alias: [
      ...(mode === "test" ? [{ find: /^react-remove-scroll$/, replacement: fileURLToPath(new URL("./node_modules/react-remove-scroll/dist/es2015/index.js", import.meta.url)) }] : []),
      { find: "@", replacement: fileURLToPath(new URL("./src", import.meta.url)) },
      // react-remove-scroll-bar adds a <style> element from script, which the page's CSP blocks: see src/lib/remove-scroll-bar.tsx.
      { find: /^react-remove-scroll-bar$/, replacement: fileURLToPath(new URL("./src/lib/remove-scroll-bar.tsx", import.meta.url)) },
    ],
  },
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
    // Radix and react-remove-scroll are bundled like in the browser build, so that the alias above also applies to their imports.
    // (Plain Node would load react-remove-scroll's CommonJS build, whose require() calls an alias cannot reach.)
    server: { deps: { inline: [/react-remove-scroll/, /radix-ui/] } },
    environmentOptions: { jsdom: { url: "http://127.0.0.1:8765/" } },
    testTimeout: 15000,
  },
}));

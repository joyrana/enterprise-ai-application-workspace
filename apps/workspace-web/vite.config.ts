/// <reference types="vitest/config" />
import { readFileSync } from "node:fs";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const apiTarget = process.env.API_PROXY_TARGET ?? "http://127.0.0.1:8000";
// Same-origin requests: the browser never needs CORS for the API (dev server and preview).
/**
 * The Content-Security-Policy that nginx sends in production, so that the browser tests (which use
 * `vite preview`) fail if the app needs anything it forbids.
 */
function productionCsp(identity: string): string {
  const template = readFileSync(new URL("../../deploy/docker/nginx.conf.template", import.meta.url), "utf-8");
  const policy = /Content-Security-Policy "([^"]+)"/.exec(template)?.[1];
  if (!policy) throw new Error("no Content-Security-Policy in nginx.conf.template");
  return policy.replaceAll("${CSP_IDENTITY}", identity);
}

const proxy = { "/api": { target: apiTarget, changeOrigin: false } };

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: true,
    proxy,
  },
  preview: {
    port: 4173,
    strictPort: true,
    proxy,
    headers: { "Content-Security-Policy": productionCsp(process.env.CSP_IDENTITY ?? "") },
  },
  // Not referenced from the published files, and removed from the production image.
  build: { sourcemap: "hidden" },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    css: false,
    coverage: {
      include: ["src/**"],
      exclude: ["src/api/schema.d.ts", "src/test/**"],
      reporter: ["text-summary"],
      // A floor, a little under today's numbers: raise it when they rise.
      thresholds: { lines: 85, branches: 79, functions: 76 },
    },
  },
});

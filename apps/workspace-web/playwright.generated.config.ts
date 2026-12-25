import { defineConfig, devices } from "@playwright/test";

/**
 * Browser tests for *generated* applications (ADR-0014). CI generates example apps into
 * .generated/, type-checks and builds them with the workspace's locked toolchain, and this
 * config serves each build with `vite preview` so the tests can open every route with axe.
 */
export interface GeneratedApp {
  name: string;
  port: number;
  /** Build output folder inside the app (Vite: dist; Angular: dist/browser). */
  outDir?: string;
}

export const GENERATED_APPS: GeneratedApp[] = [
  { name: "finance-screens", port: 4301 },
  { name: "finance-entities", port: 4302 },
  // Its config.json points at the contract-following test backend below.
  { name: "finance-entities-http", port: 4303 },
  // Access rules: people sign in, and the backend checks their roles.
  { name: "access-react", port: 4306 },
  { name: "access-angular", port: 4307, outDir: "dist/browser" },
  // Angular + Material 3 (ADR-0017), built with `ng build`.
  { name: "finance-angular", port: 4304, outDir: "dist/browser" },
  { name: "finance-angular-screens", port: 4305, outDir: "dist/browser" },
];

const python = process.env.E2E_PYTHON ?? "../../.venv/bin/python";

/** In-memory backend that follows the app's generated api/openapi.json (scripts/e2e/fake_data_api.py). */
export const DATA_API = "http://127.0.0.1:4310";

/** Stand-in identity provider (scripts/e2e/fake_oidc_provider.py), and the apps that sign in with it. */
export const IDENTITY = "http://127.0.0.1:4320";
export const ACCESS_APPS = [
  { name: "access-react", port: 4306, apiPort: 4311 },
  { name: "access-angular", port: 4307, apiPort: 4312 },
];

export default defineConfig({
  testDir: "e2e/generated",
  timeout: 60_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  retries: 0,
  forbidOnly: !!process.env.CI,
  reporter: process.env.CI ? [["list"], ["github"]] : "list",
  use: { trace: "retain-on-failure", screenshot: "only-on-failure" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    ...GENERATED_APPS.map((app) => ({
      command: `npx vite preview .generated/${app.name} --outDir ${app.outDir ?? "dist"} --host 127.0.0.1 --port ${app.port} --strictPort`,
      url: `http://127.0.0.1:${app.port}`,
      reuseExistingServer: false,
      timeout: 60_000,
    })),
    {
      command: `${python} ../../scripts/e2e/fake_data_api.py --contract .generated/finance-entities-http/api/openapi.json --port 4310`,
      url: `${DATA_API}/adjustment`,
      reuseExistingServer: false,
      timeout: 30_000,
    },
    {
      command: `${python} ../../scripts/e2e/fake_oidc_provider.py --port 4320 --audience generated-app-api ${ACCESS_APPS.map((a) => `--redirect-uri http://127.0.0.1:${a.port}/auth/callback`).join(" ")}`,
      url: `${IDENTITY}/keys`,
      reuseExistingServer: false,
      timeout: 30_000,
    },
    ...ACCESS_APPS.map((app) => ({
      command: `${python} ../../scripts/e2e/fake_data_api.py --contract .generated/${app.name}/api/openapi.json --port ${app.apiPort} --issuer ${IDENTITY}`,
      port: app.apiPort,
      reuseExistingServer: false,
      timeout: 30_000,
    })),
  ],
});

import { defineConfig, devices } from "@playwright/test";

/**
 * Sign-in with a real authorization-code + PKCE flow, against a stand-in identity provider
 * (scripts/e2e/fake_oidc_provider.py). The API runs with AUTH_MODE=oidc on its own port.
 */
const python = process.env.E2E_PYTHON ?? "../../.venv/bin/python";

export default defineConfig({
  testDir: "e2e/oidc",
  timeout: 60_000,
  expect: { timeout: 15_000 },
  retries: 0,
  forbidOnly: !!process.env.CI,
  reporter: process.env.CI ? [["list"], ["github"]] : "list",
  use: { baseURL: "http://127.0.0.1:4174", trace: "retain-on-failure" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      command: `${python} ../../scripts/e2e/fake_oidc_provider.py --port 9200`,
      url: "http://127.0.0.1:9200/keys",
      reuseExistingServer: false,
    },
    {
      command: `${python} -m uvicorn workspace_api.main:app --host 127.0.0.1 --port 8001`,
      url: "http://127.0.0.1:8001/readyz",
      reuseExistingServer: false,
      env: {
        APP_ENV: "test",
        AUTH_MODE: "oidc",
        OIDC_ISSUER: "http://127.0.0.1:9200",
        OIDC_AUDIENCE: "workspace-api",
        OIDC_WEB_CLIENT_ID: "workspace-web",
        MODEL_PROFILE: "",
      },
    },
    {
      command: "npx vite preview --host 127.0.0.1 --port 4174 --strictPort",
      url: "http://127.0.0.1:4174",
      reuseExistingServer: false,
      env: { API_PROXY_TARGET: "http://127.0.0.1:8001", CSP_IDENTITY: "http://127.0.0.1:9200" },
    },
  ],
});

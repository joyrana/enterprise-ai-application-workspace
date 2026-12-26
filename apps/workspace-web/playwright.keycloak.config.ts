import { defineConfig, devices } from "@playwright/test";

/**
 * Sign-in against a real Keycloak (scripts/e2e/keycloak): its login page, token format, key set and
 * refresh. The quicker `playwright.oidc.config.ts` covers the same flow with a stand-in.
 */
const python = process.env.E2E_PYTHON ?? "../../.venv/bin/python";
export const ISSUER = "http://127.0.0.1:8180/realms/workspace";
export const API = "http://127.0.0.1:8002";

export default defineConfig({
  testDir: "e2e/keycloak",
  timeout: 120_000,
  expect: { timeout: 20_000 },
  retries: 0,
  forbidOnly: !!process.env.CI,
  reporter: process.env.CI ? [["list"], ["github"]] : "list",
  use: { baseURL: "http://127.0.0.1:4175", trace: "retain-on-failure" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      command: "../../scripts/e2e/keycloak/start.sh",
      url: `${ISSUER}/.well-known/openid-configuration`,
      reuseExistingServer: false,
      timeout: 300_000,
    },
    {
      command: `${python} -m uvicorn workspace_api.main:app --host 127.0.0.1 --port 8002`,
      url: `${API}/readyz`,
      reuseExistingServer: false,
      env: {
        APP_ENV: "test",
        AUTH_MODE: "oidc",
        OIDC_ISSUER: ISSUER,
        OIDC_AUDIENCE: "workspace-api",
        OIDC_WEB_CLIENT_ID: "workspace-web",
        // Keycloak nests realm roles, and the group has the company's name for it.
        OIDC_ROLES_CLAIM: "realm_access.roles",
        OIDC_ROLE_MAP: "workspace-admins=org-admin",
        MODEL_PROFILE: "",
      },
    },
    {
      command: "npx vite preview --host 127.0.0.1 --port 4175 --strictPort",
      url: "http://127.0.0.1:4175",
      reuseExistingServer: false,
      env: { API_PROXY_TARGET: API, CSP_IDENTITY: "http://127.0.0.1:8180" },
    },
  ],
});

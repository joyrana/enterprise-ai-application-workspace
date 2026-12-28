import { expect, test, type Page } from "@playwright/test";
import { API, ISSUER } from "../../playwright.keycloak.config";

async function logIn(page: Page, username: string) {
  await page.getByRole("textbox", { name: "Username or email" }).fill(username);
  await page.getByRole("textbox", { name: "Password" }).fill("test-only");
  await page.getByRole("button", { name: "Sign In" }).click();
}

function tokensSent(page: Page): Set<string> {
  const tokens = new Set<string>();
  page.on("request", (request) => {
    const header = request.headers().authorization;
    if (request.url().includes("/api/v1/") && header) tokens.add(header);
  });
  return tokens;
}

test("an administrator signs in, stays signed in past the token's life, and signs out", async ({ page }) => {
  const tokens = tokensSent(page);
  const problems: string[] = [];
  page.on("console", (m) => m.type() === "error" && problems.push(m.text()));

  await page.goto("/organization");
  await expect(page).toHaveURL(/127\.0\.0\.1:8180/);
  await logIn(page, "ada");
  await expect(page.getByRole("heading", { level: 1, name: "Organization" })).toBeVisible();
  await expect(page.getByText("tenant acme")).toBeVisible();

  // Her Keycloak role became the workspace's organization admin.
  const token = [...tokens][0] ?? "";
  const me = await page.request.get(`${API}/api/v1/me`, { headers: { Authorization: token } });
  expect(await me.json()).toMatchObject({ tenant_id: "acme", roles: ["org-admin"] });

  // Tokens live for 75 seconds here and are renewed a minute before they end, in the background.
  await page.waitForResponse((r) => r.url().endsWith("/protocol/openid-connect/token") && r.ok(), { timeout: 40_000 });
  await page.getByRole("link", { name: "Projects" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Projects" })).toBeVisible();
  await expect.poll(() => tokens.size).toBeGreaterThan(1);

  // A reload goes through the provider's own session: no second login.
  await page.reload();
  await expect(page.getByRole("heading", { level: 1, name: "Projects" })).toBeVisible();

  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("textbox", { name: "Username or email" })).toBeVisible();
  expect(problems).toEqual([]);
});

test("someone without the group is not an administrator", async ({ page }) => {
  const tokens = tokensSent(page);
  await page.goto("/projects");
  await logIn(page, "vic");
  await expect(page.getByRole("heading", { level: 1, name: "Projects" })).toBeVisible();
  const headers = { Authorization: [...tokens][0] ?? "" };
  expect((await page.request.get(`${API}/api/v1/me`, { headers })).ok()).toBe(true);
  expect((await page.request.get(`${API}/api/v1/org/audit`, { headers })).status()).toBe(403);
});

test("a genuine token issued for another application is refused", async ({ request }) => {
  const answer = await request.post(`${ISSUER}/protocol/openid-connect/token`, {
    form: { grant_type: "password", client_id: "another-app", username: "ada", password: "test-only" },
  });
  const { access_token } = (await answer.json()) as { access_token: string };
  expect(access_token).toBeTruthy();
  const refused = await request.get(`${API}/api/v1/projects`, { headers: { Authorization: `Bearer ${access_token}` } });
  expect(refused.status()).toBe(401);
});

import { expect, test } from "@playwright/test";

test("people sign in with the identity provider, and requests carry only their token", async ({ page }) => {
  const sent: Record<string, string>[] = [];
  page.on("request", (request) => {
    if (request.url().includes("/api/v1/projects")) sent.push(request.headers());
  });

  // A deep link survives the round trip through the provider.
  await page.goto("/organization");
  await expect(page.getByRole("heading", { level: 1, name: "Organization" })).toBeVisible();
  await expect(page.getByText("e2e-user · tenant e2e")).toBeVisible();
  expect(new URL(page.url()).pathname + new URL(page.url()).search).toBe("/organization");

  await page.getByRole("link", { name: "Projects" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Projects" })).toBeVisible();
  await expect.poll(() => sent.length).toBeGreaterThan(0);
  expect(sent[0]?.authorization).toMatch(/^Bearer ey/);
  expect(sent[0]?.["x-dev-user"]).toBeUndefined();

  // Tokens stay in memory.
  const stored = await page.evaluate(() => JSON.stringify([{ ...localStorage }, { ...sessionStorage }]));
  expect(stored).not.toContain("access_token");

  // Reloading signs in again through the provider's session.
  await page.reload();
  await expect(page.getByText("e2e-user · tenant e2e")).toBeVisible();
});

test("the API refuses forged identity headers", async ({ request }) => {
  const response = await request.get("/api/v1/projects", {
    headers: { "X-Dev-Tenant": "e2e", "X-Dev-User": "root", "X-Dev-Roles": "org-admin" },
  });
  expect(response.status()).toBe(401);
});

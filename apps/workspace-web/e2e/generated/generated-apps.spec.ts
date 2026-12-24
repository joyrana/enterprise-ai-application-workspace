import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { ACCESS_APPS, DATA_API, GENERATED_APPS, IDENTITY } from "../../playwright.generated.config";

/** Every route of every generated app renders, logs no errors, and has no serious or critical axe violations. */
for (const app of GENERATED_APPS) {
  test(`generated app ${app.name}: every screen renders accessibly`, async ({ page, request }) => {
    await request.post(`${IDENTITY}/test/roles?roles=analyst`); // for the apps that sign in
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("console", (m) => {
      if (m.type() === "error") errors.push(m.text());
    });

    await page.goto(`http://127.0.0.1:${app.port}/`);
    const nav = page.getByRole("navigation", { name: "Screens" });
    const links = nav.getByRole("link");
    await expect(links.first()).toBeVisible();
    const count = await links.count();
    expect(count, "screens in the navigation").toBeGreaterThan(0);

    for (let i = 0; i < count; i += 1) {
      const link = links.nth(i);
      const label = (await link.textContent())?.trim() ?? "";
      await link.click();
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      const results = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
        // Fluent's focus manager (tabster) adds aria-hidden focus sentinels; library internals (ADR-0010).
        .exclude("[data-tabster-dummy]")
        .analyze();
      const serious = results.violations
        .filter((v) => v.impact === "serious" || v.impact === "critical")
        .map((v) => `${v.id}: ${v.help} — ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`);
      expect(serious, `axe on "${label}" in ${app.name}`).toEqual([]);
    }
    expect(errors, "browser errors").toEqual([]);
  });
}

test("generated app finance-entities: records are created, listed, referenced and kept across reloads", async ({
  page,
}) => {
  const app = GENERATED_APPS.find((a) => a.name === "finance-entities");
  if (!app) throw new Error("finance-entities is not configured");
  const base = `http://127.0.0.1:${app.port}`;
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));

  // A transaction first, so an adjustment can reference it.
  await page.goto(`${base}/transaction`);
  await expect(page.getByText("No transaction records yet.")).toBeVisible();
  await page.getByRole("button", { name: "New transaction" }).click();
  await expect(page).toHaveURL(`${base}/transaction/new`);
  const txForm = page.getByRole("form", { name: "New transaction" });
  await txForm.getByRole("spinbutton", { name: /Risk score/ }).fill("0.8");
  await txForm.getByRole("button", { name: "Save" }).click();
  await expect(page).toHaveURL(`${base}/transaction`);
  const txTable = page.getByRole("table", { name: "Transaction" });
  await expect(txTable.getByRole("cell", { name: "0.8", exact: true })).toBeVisible();

  // Navigation action from the list to the form.
  await page.goto(`${base}/adjustment`);
  await page
    .getByRole("toolbar", { name: "Adjustment actions" })
    .getByRole("button", { name: "New adjustment" })
    .click();
  await expect(page).toHaveURL(`${base}/adjustment/new`);
  const form = page.getByRole("form", { name: "New adjustment" });

  // Submitting empty: the required amount is reported by the field and in the summary; nothing is saved.
  await form.getByRole("button", { name: "Save" }).click();
  const amount = form.getByRole("textbox", { name: /Amount/ });
  await expect(amount).toHaveAttribute("aria-invalid", "true");
  await expect(form.getByText("Fix 2 field(s)").locator("..")).toContainText("Amount, Kind");
  const invalid = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .exclude("[data-tabster-dummy]")
    .analyze();
  expect(
    invalid.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id),
    "axe with validation errors shown",
  ).toEqual([]);

  // Valid input, including a decimal amount and a reference to the transaction.
  await amount.fill("125.50");
  await form.getByRole("combobox", { name: /Kind/ }).selectOption("reclass");
  await form.getByRole("combobox", { name: /Transaction/ }).selectOption({ label: "0.8" });
  await form.getByRole("button", { name: "Save" }).click();
  await expect(page).toHaveURL(`${base}/adjustment`);
  const row = page.getByRole("table", { name: "Adjustment" }).getByRole("row").nth(1);
  await expect(row).toContainText("125.50");
  await expect(row).toContainText("reclass");
  await expect(row).toContainText("0.8");

  // Records live in the browser store and survive a reload.
  await page.reload();
  await expect(page.getByRole("table", { name: "Adjustment" }).getByRole("row").nth(1)).toContainText("reclass");

  // Cancel goes back without saving.
  await page.getByRole("button", { name: "New adjustment" }).click();
  await page.getByRole("form", { name: "New adjustment" }).getByRole("button", { name: "Cancel" }).click();
  await expect(page).toHaveURL(`${base}/adjustment`);
  await expect(page.getByRole("table", { name: "Adjustment" }).getByRole("row")).toHaveCount(2);

  // Edit: the form opens with the record's values, saving replaces it.
  await page.getByRole("button", { name: "Edit 125.50" }).click();
  await expect(page).toHaveURL(new RegExp(`^${base}/adjustment/new\\?id=`));
  await expectEditing(page);
  await page
    .getByRole("form", { name: "New adjustment" })
    .getByRole("combobox", { name: /Kind/ })
    .selectOption("write-off");
  await page.getByRole("form", { name: "New adjustment" }).getByRole("button", { name: "Save" }).click();
  await expect(page).toHaveURL(`${base}/adjustment`);
  const rows = page.getByRole("table", { name: "Adjustment" }).getByRole("row");
  await expect(rows).toHaveCount(2);
  await expect(rows.nth(1)).toContainText("write-off");

  // Delete asks first; "Keep" leaves the record, confirming removes it.
  await page.getByRole("button", { name: "Delete 125.50" }).click();
  const dialog = page.getByRole("dialog", { name: "Delete 125.50?" });
  await expect(dialog).toBeVisible();
  // Let the open animation finish (a fading surface is partly transparent), then check the dialog
  // itself; the page behind it was checked above without the dialog.
  await dialog.evaluate((el) => Promise.all(el.getAnimations({ subtree: true }).map((a) => a.finished)));
  await expectNoSeriousAxe(page, "delete confirmation", '[role="dialog"]');
  await dialog.getByRole("button", { name: "Keep" }).click();
  await expect(dialog).toBeHidden();
  await expect(rows).toHaveCount(2);
  await page.getByRole("button", { name: "Delete 125.50" }).click();
  await dialog.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(page.getByText("No adjustment records yet.")).toBeVisible();
  await page.reload();
  await expect(page.getByText("No adjustment records yet.")).toBeVisible();
  expect(errors).toEqual([]);
});

test("generated app finance-entities-http: records are created, edited and deleted through the API contract", async ({
  page,
  request,
}) => {
  const app = GENERATED_APPS.find((a) => a.name === "finance-entities-http");
  if (!app) throw new Error("finance-entities-http is not configured");
  const base = `http://127.0.0.1:${app.port}`;
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => {
    if (m.type() === "error" || m.type() === "warning") errors.push(m.text());
  });
  const server = async (collection: string) => {
    const response = await request.get(`${DATA_API}/${collection}`);
    expect(response.ok()).toBe(true);
    return ((await response.json()) as { items: Array<Record<string, unknown>> }).items;
  };

  await page.goto(`${base}/transaction`);
  await expect(page.getByText("No transaction records yet.")).toBeVisible();
  await page.getByRole("button", { name: "New transaction" }).click();
  await page
    .getByRole("form", { name: "New transaction" })
    .getByRole("spinbutton", { name: /Risk score/ })
    .fill("0.8");
  await page.getByRole("form", { name: "New transaction" }).getByRole("button", { name: "Save" }).click();
  await expect(page).toHaveURL(`${base}/transaction`);
  const [transaction] = await server("transaction");
  expect(transaction).toMatchObject({ "risk-score": 0.8 });

  await page.goto(`${base}/adjustment/new`);
  const form = page.getByRole("form", { name: "New adjustment" });
  await form.getByRole("textbox", { name: /Amount/ }).fill("125.50");
  await form.getByRole("combobox", { name: /Kind/ }).selectOption("reclass");
  await form.getByRole("combobox", { name: /Transaction/ }).selectOption({ label: "0.8" });
  await form.getByRole("button", { name: "Save" }).click();
  await expect(page).toHaveURL(`${base}/adjustment`);
  const [saved] = await server("adjustment");
  expect(saved).toMatchObject({ amount: "125.50", kind: "reclass", transaction: transaction?.id });

  // A fresh page load reads from the server, including the referenced record's name.
  await page.reload();
  const row = page.getByRole("table", { name: "Adjustment" }).getByRole("row").nth(1);
  await expect(row).toContainText("reclass");
  await expect(row).toContainText("0.8");

  // Opening the edit URL directly: the record and the reference options load, then the form shows them.
  await page.goto(`${base}/adjustment/new?id=${encodeURIComponent(String(saved?.id))}`);
  await expectEditing(page);
  await page
    .getByRole("form", { name: "New adjustment" })
    .getByRole("combobox", { name: /Kind/ })
    .selectOption("accrual");
  await page.getByRole("form", { name: "New adjustment" }).getByRole("button", { name: "Save" }).click();
  await expect(page).toHaveURL(`${base}/adjustment`);
  expect(await server("adjustment")).toEqual([{ ...saved, kind: "accrual", _version: 2 }]);

  await page.getByRole("button", { name: "Delete 125.50" }).click();
  await page
    .getByRole("dialog", { name: "Delete 125.50?" })
    .getByRole("button", { name: "Delete", exact: true })
    .click();
  await expect(page.getByText("No adjustment records yet.")).toBeVisible();
  expect(await server("adjustment")).toEqual([]);
  expect(errors).toEqual([]);
});

/** The adjustment form is in edit mode for the record created above (amount 125.50, transaction 0.8). */
async function expectEditing(page: Page) {
  const form = page.getByRole("form", { name: "New adjustment" });
  await expect(page.getByText("Editing 125.50")).toBeVisible();
  await expect(form.getByRole("textbox", { name: /Amount/ })).toHaveValue("125.50");
  await expect(form.getByRole("combobox", { name: /Transaction/ }).locator("option:checked")).toHaveText("0.8");
}

async function expectNoSeriousAxe(page: Page, what: string, include?: string) {
  // Let finite animations and transitions finish (fading text is partly transparent mid-way).
  await page.evaluate(() =>
    Promise.all(
      document
        .getAnimations()
        .filter((a) => a.effect?.getTiming().iterations !== Infinity)
        .map((a) => a.finished.catch(() => undefined)),
    ),
  );
  let builder = new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .exclude("[data-tabster-dummy]");
  if (include) builder = builder.include(include);
  const results = await builder.analyze();
  const serious = results.violations
    .filter((v) => v.impact === "serious" || v.impact === "critical")
    .map((v) => `${v.id}: ${v.help} — ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`);
  expect(serious, `axe with ${what}`).toEqual([]);
}

test("generated Angular app: Material 3 forms validate, save, list references and persist", async ({ page }) => {
  const app = GENERATED_APPS.find((a) => a.name === "finance-angular");
  if (!app) throw new Error("finance-angular is not configured");
  const base = `http://127.0.0.1:${app.port}`;
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text());
  });

  await page.goto(`${base}/transaction`);
  await expect(page.getByText("No transaction records yet.")).toBeVisible();
  await page.getByRole("button", { name: "New transaction" }).click();
  await expect(page).toHaveURL(`${base}/transaction/new`);
  const txForm = page.getByRole("form", { name: "New transaction" });
  await txForm.getByRole("spinbutton", { name: /Risk score/ }).fill("0.8");
  await txForm.getByRole("button", { name: "Save" }).click();
  await expect(page).toHaveURL(`${base}/transaction`);
  await expect(
    page.getByRole("table", { name: "Transaction" }).getByRole("cell", { name: "0.8", exact: true }),
  ).toBeVisible();

  await page.goto(`${base}/adjustment/new`);
  const form = page.getByRole("form", { name: "New adjustment" });
  // Submitting empty: Material shows the field errors and the summary names the fields; nothing is saved.
  await form.getByRole("button", { name: "Save" }).click();
  const amount = form.getByRole("textbox", { name: /Amount/ });
  // Material leaves aria-invalid unset on an empty required field (aria-required says it) and links
  // the error message instead, so assistive technology reads it with the field.
  await expect(amount).toHaveAttribute("aria-required", "true");
  await expect(amount).toHaveAttribute("aria-describedby", /mat-mdc-error/);
  const describedBy = (await amount.getAttribute("aria-describedby")) ?? "";
  await expect(page.locator(`#${describedBy.split(" ").find((id) => id.startsWith("mat-mdc-error"))}`)).toHaveText(
    "This field is required.",
  );
  await expect(form.getByRole("alert")).toContainText("Amount");
  await expectNoSeriousAxe(page, "Angular validation errors");

  await amount.fill("125.50");
  await form.getByRole("combobox", { name: /Kind/ }).selectOption("reclass");
  await form.getByRole("combobox", { name: /Transaction/ }).selectOption({ label: "0.8" });
  await form.getByRole("button", { name: "Save" }).click();
  await expect(page).toHaveURL(`${base}/adjustment`);
  const row = page.getByRole("table", { name: "Adjustment" }).getByRole("row").nth(1);
  await expect(row).toContainText("125.50");
  await expect(row).toContainText("reclass");
  await expect(row).toContainText("0.8");

  await page.reload();
  await expect(page.getByRole("table", { name: "Adjustment" }).getByRole("row").nth(1)).toContainText("reclass");
  expect(errors).toEqual([]);
});

/** Signs in with a role and returns the access token that the app sends to its backend. */
async function openAs(page: Page, base: string, api: string, role: string, path: string): Promise<string> {
  await page.request.post(`${IDENTITY}/test/roles?roles=${role}`);
  const sent = page.waitForRequest((r) => r.url().startsWith(api) && r.method() === "GET");
  await page.goto(base + path);
  return (await (await sent).headerValue("authorization")) ?? "";
}

for (const app of ACCESS_APPS) {
  test(`${app.name}: roles decide what people see, and the backend refuses the same calls`, async ({
    page,
    request,
  }) => {
    const base = `http://127.0.0.1:${app.port}`;
    const api = `http://127.0.0.1:${app.apiPort}`;
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));

    // An analyst may do everything with adjustments, and add transactions but not change them.
    const analyst = await openAs(page, base, api, "analyst", "/transaction");
    expect(analyst).toMatch(/^Bearer /);
    await page.getByRole("button", { name: "New transaction" }).click();
    await page.getByRole("spinbutton", { name: /Risk score/ }).fill("0.8");
    await page.getByRole("button", { name: "Save" }).click();
    const transactions = page.getByRole("table", { name: "Transaction" });
    await expect(transactions).toContainText("0.8");
    await expect(transactions.getByRole("button", { name: /Edit|Delete/ })).toHaveCount(0);

    await page.getByRole("link", { name: "New adjustment" }).click();
    const form = page.getByRole("form", { name: "New adjustment" });
    await form.getByRole("textbox", { name: /Amount/ }).fill("abc");
    await form.getByRole("button", { name: "Save" }).click();
    await expect(form.getByText("Enter an amount such as 1250.50.")).toBeVisible();
    // More digits than a floating-point number can hold.
    await form.getByRole("textbox", { name: /Amount/ }).fill("12345678901234567.10");
    await form.getByRole("combobox", { name: /Kind/ }).selectOption("reclass");
    await form.getByRole("combobox", { name: /Transaction/ }).selectOption({ label: "0.8" });
    await form.getByLabel(/Evidence/).setInputFiles({
      name: "evidence.csv",
      mimeType: "text/csv",
      buffer: Buffer.from("id,amount\n1,2\n"),
    });
    await form.getByLabel(/Effective at/).fill("2026-03-01T09:30");
    await form.getByRole("checkbox", { name: "Urgent" }).check();
    await form.getByRole("button", { name: "Save" }).click();
    const row = page.getByRole("table", { name: "Adjustment" }).getByRole("row").nth(1);
    await expect(row).toContainText("12,345,678,901,234,567.10");
    await expect(row).toContainText("0.8");
    const download = page.waitForEvent("download");
    await row.getByRole("button", { name: "Download evidence.csv" }).click();
    expect((await download).suggestedFilename()).toBe("evidence.csv");

    const as = (token: string) => ({ headers: { Authorization: token } });
    const list = async () =>
      ((await (await request.get(`${api}/adjustment`, as(analyst))).json()) as { items: Record<string, unknown>[] })
        .items;
    const [stored] = await list();
    if (!stored) throw new Error("the adjustment was not stored");
    expect(stored).toMatchObject({ amount: "12345678901234567.10", urgent: true, _version: 1 });
    expect(stored.evidence).toMatchObject({ name: "evidence.csv", size: 14 });
    expect(String(stored["effective-at"])).toMatch(/Z$/);

    // Two people edit the same record: the second save is refused, not silently applied over the first.
    await row.getByRole("button", { name: /^Edit/ }).click();
    await expect(form.getByRole("textbox", { name: /Amount/ })).toHaveValue("12345678901234567.10");
    await expect(form.getByLabel(/Effective at/)).toHaveValue("2026-03-01T09:30");
    const { id, _version, ...values } = stored;
    const item = `${api}/adjustment/${String(id)}`;
    const colleague = await request.put(item, {
      headers: { Authorization: analyst, "If-Match": `"${String(_version)}"` },
      data: { ...values, amount: "7.00" },
    });
    expect(colleague.status()).toBe(200);
    await form.getByRole("combobox", { name: /Kind/ }).selectOption("accrual");
    await form.getByRole("button", { name: "Save" }).click();
    await expect(form.getByText(/Someone else changed this record/)).toBeVisible();
    // Opened again, the change goes through and the file that was not touched is still there.
    await page.getByRole("link", { name: "Adjustment", exact: true }).click();
    await page.getByRole("button", { name: "Edit 7.00" }).click();
    await expect(form.getByRole("textbox", { name: /Amount/ })).toHaveValue("7.00");
    await form.getByRole("combobox", { name: /Kind/ }).selectOption("accrual");
    await form.getByRole("button", { name: "Save" }).click();
    await expect(row).toContainText("accrual");
    expect((await list())[0]).toMatchObject({
      amount: "7.00",
      kind: "accrual",
      _version: 3,
      evidence: stored.evidence,
    });

    // An approver may only read adjustments.
    await page.context().clearCookies();
    const approver = await openAs(page, base, api, "approver-role", "/adjustment");
    await expect(row).toContainText("7.00");
    await expect(page.getByRole("button", { name: /New|Edit|Delete/ })).toHaveCount(0);
    await expect(page.getByRole("navigation", { name: "Screens" }).getByRole("link")).toHaveText(["Adjustment"]);
    await page.goto(`${base}/adjustment/new?id=${String(id)}`);
    await expect(page.getByText("Your role does not give you access to this page.")).toBeVisible();
    await expect(page.getByRole("form")).toHaveCount(0);

    // The same calls, made without the app, are refused by the backend.
    const match = { headers: { Authorization: approver, "If-Match": '"3"' } };
    expect((await request.get(item, as(approver))).status()).toBe(200);
    expect((await request.post(`${api}/adjustment`, { ...as(approver), data: values })).status()).toBe(403);
    expect((await request.put(item, { ...match, data: values })).status()).toBe(403);
    expect((await request.delete(item, match)).status()).toBe(403);
    expect((await request.get(`${api}/transaction`, as(approver))).status()).toBe(403);
    expect((await request.get(item)).status()).toBe(401);
    expect(await list()).toHaveLength(1);
    expect(errors).toEqual([]);
  });
}

for (const name of ["finance-entities", "finance-angular"]) {
  test(`${name}: long lists are paged, sorted and searched`, async ({ page }) => {
    const app = GENERATED_APPS.find((a) => a.name === name);
    if (!app) throw new Error(`${name} is not configured`);
    const base = `http://127.0.0.1:${app.port}`;
    await page.goto(`${base}/adjustment`);
    await page.evaluate(() => {
      const records = Array.from({ length: 30 }, (_, i) => ({
        id: `r${i}`,
        _version: 1,
        amount: `${i}.00`,
        kind: i % 2 ? "accrual" : "reclass",
        transaction: null,
      }));
      localStorage.setItem("generated-app:adjustment", JSON.stringify(records));
    });
    await page.reload();
    const rows = page.getByRole("table", { name: "Adjustment" }).getByRole("row");
    await expect(rows).toHaveCount(26);
    await page.getByRole("button", { name: /^Amount/ }).click();
    await expect(page.getByRole("columnheader", { name: /Amount/ })).toHaveAttribute("aria-sort", "ascending");
    await page.getByRole("button", { name: /^Amount/ }).click();
    await expect(rows.nth(1)).toContainText("29.00"); // by amount, not alphabetically (9.00)
    await page.getByRole("button", { name: "Next" }).click();
    await expect(rows).toHaveCount(6);
    await expect(page.getByText("Page 2")).toBeVisible();
    await expectNoSeriousAxe(page, "a paged list");
    await page.getByRole("searchbox", { name: "Search Adjustment" }).fill("28.");
    await expect(rows).toHaveCount(2);
    await page.getByRole("searchbox", { name: "Search Adjustment" }).fill("nothing like this");
    await expect(page.getByText("Nothing matches your search.")).toBeVisible();
  });
}

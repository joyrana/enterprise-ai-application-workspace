// Run with `npm test` (Node's own test runner; no extra packages).
import assert from "node:assert/strict";
import { test } from "node:test";
import { compareDecimals, formatDecimal, normalizeDecimal } from "../src/data/decimal.ts";
import { createPager } from "../src/data/pager.ts";
import { createHttpStore, createLocalFiles, createLocalStore, StoreError } from "../src/data/store.ts";

function memory(): Pick<Storage, "getItem" | "setItem"> {
  const values = new Map<string, string>();
  return { getItem: (k) => values.get(k) ?? null, setItem: (k, v) => void values.set(k, v) };
}
const compare = (_: string, a: unknown, b: unknown) => compareDecimals(String(a), String(b));

test("money keeps every digit", () => {
  assert.equal(normalizeDecimal(" 0125.50 "), "125.50");
  assert.equal(normalizeDecimal("-0.00"), "0.00");
  assert.equal(normalizeDecimal("1e3"), null);
  assert.equal(formatDecimal("12345678901234567890.10", "en"), "12,345,678,901,234,567,890.10");
  assert.equal(formatDecimal("-1234.5", "en"), "-1,234.5");
  assert.equal(compareDecimals("9.99", "10.0"), -1);
  assert.equal(compareDecimals("1.10", "1.1"), 0);
});

test("a stale change is refused instead of overwriting someone else's", async () => {
  const storage = memory();
  const [mine, theirs] = [createLocalStore("x", storage, compare), createLocalStore("x", storage, compare)];
  const record = await mine.create({ amount: "1.00" });
  await theirs.update(record.id, record._version, { amount: "2.00" });
  const stale = (error: unknown) => error instanceof StoreError && error.status === 412;
  await assert.rejects(mine.update(record.id, record._version, { amount: "3.00" }), stale);
  await assert.rejects(mine.remove(record.id, record._version), stale);
  assert.equal((await mine.get(record.id))?._version, 2);
});

test("lists are paged, searched and sorted", async () => {
  const store = createLocalStore("x", memory(), compare);
  for (let i = 0; i < 30; i += 1) await store.create({ amount: `${i}.00`, note: i % 2 ? "odd" : "even" });
  const first = await store.page({ sort: "amount", descending: true });
  assert.equal(first.items.length, 25);
  assert.equal((first.items[0] as unknown as { amount: string }).amount, "29.00");
  const second = await store.page({ sort: "amount", descending: true, cursor: first.next_cursor });
  assert.equal(second.items.length, 5);
  assert.equal(second.next_cursor, null);
  assert.equal((await store.page({ q: "ODD" })).items.length, 15);
});

test("a list keeps up with changes and never shows an older answer", async () => {
  const store = createLocalStore("x", memory(), compare);
  for (let i = 0; i < 26; i += 1) await store.create({ amount: `${i}.00` });
  const pager = createPager(store);
  const settled = async () => {
    while (pager.state().loading) await new Promise((resolve) => setTimeout(resolve));
    return pager.state();
  };
  const stop = pager.start();
  assert.equal((await settled()).hasNext, true);
  pager.next();
  const last = await settled();
  assert.deepEqual([last.page, last.items.length], [2, 1]);
  await store.remove(last.items[0]!.id, 1); // page 2 is now empty
  assert.deepEqual([(await settled()).page, pager.state().items.length], [1, 25]);
  pager.search("7");
  pager.search("24.");
  assert.equal((await settled()).items.length, 1);
  stop();
});

test("the HTTP store sends the token and the version it saw", async (t) => {
  const calls: { url: string; init: RequestInit }[] = [];
  t.mock.method(globalThis, "fetch", async (url: string, init: RequestInit) => {
    calls.push({ url, init });
    if (init.method === "DELETE") return new Response(null, { status: 403 });
    return Response.json({ id: "a/b", _version: 4 });
  });
  const store = createHttpStore("https://api.example.com/", "x", async () => ({ Authorization: "Bearer t" }));
  await store.update("a/b", 3, { note: "n" });
  assert.equal(calls[0]?.url, "https://api.example.com/x/a%2Fb");
  const headers = calls[0]?.init.headers as Record<string, string>;
  assert.equal(headers["Authorization"], "Bearer t");
  assert.equal(headers["If-Match"], '"3"');
  await assert.rejects(store.remove("a", 1), /not allowed/);
});

test("files keep their bytes", async () => {
  const files = createLocalFiles(memory());
  const bytes = new Uint8Array([0, 255, 128, 10]);
  const ref = await files.upload(new File([bytes], "a.bin"));
  assert.equal(ref.name, "a.bin");
  assert.deepEqual(new Uint8Array(await (await files.download(ref)).arrayBuffer()), bytes);
  await assert.rejects(files.upload(new File([new Uint8Array(1024 * 1024 + 1)], "big")), /1 MB/);
});

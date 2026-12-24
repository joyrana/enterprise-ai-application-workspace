// Fails when the JavaScript that every visitor downloads first grows past its budget.
import { readFileSync } from "node:fs";
import { gzipSync } from "node:zlib";

const BUDGET_KB = 165; // compressed; 146 kB when this was written
const html = readFileSync("dist/index.html", "utf8");
const files = [...html.matchAll(/(?:src|href)="\/(assets\/[^"]+\.js)"/g)].map((m) => m[1]);
if (files.length === 0) throw new Error("dist/index.html loads no scripts");
const size = files.reduce((sum, file) => sum + gzipSync(readFileSync(`dist/${file}`)).length, 0) / 1000;
console.log(`First download: ${size.toFixed(0)} kB compressed (budget ${BUDGET_KB} kB)`);
if (size > BUDGET_KB) {
  console.error("Load the new code on demand (see src/App.tsx), or raise the budget on purpose.");
  process.exit(1);
}

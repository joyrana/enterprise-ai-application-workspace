// Copies the specification's JSON Schema next to the web app, which builds its form editor from it.
// The app's image does not contain ../../contracts. With --check, fails if the copy is stale.
import { readFileSync, writeFileSync } from "node:fs";

const source = readFileSync("../../contracts/application-spec.schema.json", "utf8");
const target = "src/api/application-spec.schema.json";
if (process.argv.includes("--check")) {
  if (readFileSync(target, "utf8") !== source) {
    console.error(`${target} is stale. Run \`npm run gen:api\` after exporting contracts.`);
    process.exit(1);
  }
} else {
  writeFileSync(target, source);
}

import { readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const tokensPath = resolve(here, "../../../../AIDocs/05-UI-UX/tokens/tokens.json");
const tokens = JSON.parse(readFileSync(tokensPath, "utf8"));

const lines = [":root {"];
for (const [group, values] of Object.entries(tokens)) {
  if (typeof values !== "object" || values === null) {
    continue;
  }
  for (const [name, value] of Object.entries(values)) {
    lines.push(`  --${group}-${name}: ${value};`);
  }
}
lines.push("}", "");
writeFileSync(resolve(here, "../src/tokens.css"), `${lines.join("\n")}`, "utf8");

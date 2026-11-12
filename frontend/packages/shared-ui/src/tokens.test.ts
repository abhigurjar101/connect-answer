import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const here = dirname(fileURLToPath(import.meta.url));

describe("design tokens", () => {
  it("keeps the generated css aligned with tokens.json", () => {
    const tokens = JSON.parse(
      readFileSync(resolve(here, "../../../../AIDocs/05-UI-UX/tokens/tokens.json"), "utf8"),
    ) as { color: Record<string, string> };
    const css = readFileSync(resolve(here, "./tokens.css"), "utf8");
    for (const [name, value] of Object.entries(tokens.color)) {
      expect(css).toContain(`--color-${name}: ${value};`);
    }
  });
});

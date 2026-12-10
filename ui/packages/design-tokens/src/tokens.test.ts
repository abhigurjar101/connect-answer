import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

import { tokens } from "./index";

const here = dirname(fileURLToPath(import.meta.url));
const read = (path: string) => readFileSync(resolve(here, path), "utf8");

describe("design tokens", () => {
  const css = read("./generated/tokens.css");

  it("keeps the generated CSS aligned with the brand tokens in AIDocs", () => {
    const brand = JSON.parse(read("../../../../AIDocs/05-UI-UX/tokens/tokens.json")) as {
      color: Record<string, string>;
      space: Record<string, string>;
      radius: Record<string, string>;
    };
    for (const [name, value] of Object.entries(brand.color)) {
      expect(css).toContain(`--color-${name}: ${value};`);
    }
    for (const [name, value] of Object.entries(brand.space)) {
      expect(css).toContain(`--space-${name}: ${value};`);
    }
    for (const [name, value] of Object.entries(brand.radius)) {
      expect(css).toContain(`--radius-${name}: ${value};`);
    }
  });

  it("keeps the generated CSS aligned with the shell tokens", () => {
    const shell = JSON.parse(read("../tokens/shell.tokens.json")) as {
      az: Record<string, { $type?: string; $value: unknown }>;
    };
    for (const [name, token] of Object.entries(shell.az)) {
      if (token.$type === "color") {
        expect(css).toContain(`--az-${name}: ${(token.$value as { hex: string }).hex};`);
      } else {
        expect(css).toContain(`--az-${name}: `);
      }
    }
  });

  it("is a W3C DTCG document", () => {
    const dtcg = JSON.parse(read("./generated/tokens.dtcg.json")) as Record<
      string,
      Record<string, unknown>
    >;
    expect(dtcg.color?.$type).toBe("color");
    expect(dtcg.color?.accent).toMatchObject({ $value: { colorSpace: "srgb", hex: "#0b5cad" } });
    expect(dtcg.az?.canvas).toMatchObject({ $type: "color" });
  });

  it("exports flat values for React Native", () => {
    expect(tokens["color-accent"]).toBe("#0b5cad");
    expect(tokens["az-control"]).toBe("36px");
  });

  it("maps Tailwind utilities onto the tokens without re-declaring values", () => {
    const tailwind = read("./generated/tailwind.css");
    expect(tailwind).toContain("@theme inline");
    expect(tailwind).toContain("--color-accent: var(--color-accent);");
    expect(tailwind).not.toMatch(/#[0-9a-f]{3,8}/i);
  });
});

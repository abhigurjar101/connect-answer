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

  it("overrides only existing tokens in the dark theme, and only when opted in", () => {
    const dark = JSON.parse(read("../tokens/dark.tokens.json")) as Record<string, Record<string, string>>;
    const block = css.slice(css.indexOf(':root[data-theme="dark"] {'));
    expect(block).toContain("color-scheme: dark;");
    for (const group of ["color", "az"]) {
      for (const [name, value] of Object.entries(dark[group] ?? {})) {
        expect(css.indexOf(`--${group}-${name}: `)).toBeLessThan(css.indexOf(":root[data-theme"));
        expect(block).toContain(`--${group}-${name}: ${value};`);
      }
    }
    // The OS setting alone never switches screens that were not designed for dark.
    expect(css).not.toContain("prefers-color-scheme");
  });

  it("maps Tailwind utilities onto the tokens without re-declaring values", () => {
    const tailwind = read("./generated/tailwind.css");
    expect(tailwind).toContain("@theme inline");
    expect(tailwind).toContain("--color-accent: var(--color-accent);");
    expect(tailwind).not.toMatch(/#[0-9a-f]{3,8}/i);
  });
});

/** WCAG 2 contrast ratio of two #rrggbb colours. */
function contrast(a: string, b: string): number {
  const lum = (hex: string) => {
    const [r, g, bl] = [1, 3, 5].map((i) => {
      const c = parseInt(hex.slice(i, i + 2), 16) / 255;
      return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r! + 0.7152 * g! + 0.0722 * bl!;
  };
  const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
  return (hi! + 0.05) / (lo! + 0.05);
}

describe("theme contrast (WCAG AA, 4.5:1 for text)", () => {
  const css = read("./generated/tokens.css");
  const block = (selector: string) => css.slice(css.indexOf(selector), css.indexOf("}", css.indexOf(selector)));
  const values = (text: string) => Object.fromEntries([...text.matchAll(/(--[\w-]+): (#[0-9a-f]{6});/gi)].map((m) => [m[1], m[2]]));
  const light = values(block(":root {"));
  const dark = { ...light, ...values(block(':root[data-theme="dark"]')) };
  // Text colour, background it sits on.
  const pairs = [
    ["--az-text", "--az-surface"],
    ["--az-text", "--az-canvas"],
    ["--az-subtle", "--az-surface"],
    ["--az-subtle", "--az-canvas"],
    ["--az-danger", "--az-surface"],
    ["--az-on-danger", "--az-danger"],
    ["--az-success-text", "--az-success-soft"],
    ["--az-danger", "--az-danger-soft"],
    ["--az-warning-text", "--az-warning-soft"],
    ["--color-ink", "--color-paper"],
    ["--color-muted", "--color-paper"],
    ["--color-accent", "--az-surface"],
    ["--color-accent-ink", "--color-accent"],
    ["--color-danger", "--color-paper"],
  ] as const;

  for (const [name, theme] of [["light", light], ["dark", dark]] as const) {
    it.each(pairs)(`${name}: %s on %s`, (fg, bg) => {
      expect(theme[fg], fg).toBeDefined();
      expect(theme[bg], bg).toBeDefined();
      expect(contrast(theme[fg]!, theme[bg]!)).toBeGreaterThanOrEqual(4.5);
    });
  }
});

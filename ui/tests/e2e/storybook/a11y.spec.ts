import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

/** The stories in the static build: every component, each checked in both themes. */
const index = JSON.parse(
  readFileSync(fileURLToPath(new URL("../../../packages/ui-web/storybook-static/index.json", import.meta.url)), "utf8"),
) as { entries: Record<string, { id: string; title: string; name: string; type: string }> };
const stories = Object.values(index.entries).filter((entry) => entry.type === "story");

test("the build has stories", () => {
  expect(stories.length).toBeGreaterThan(20);
});

for (const theme of ["light", "dark"] as const) {
  for (const story of stories) {
    test(`${theme}: ${story.title} / ${story.name}`, async ({ page }) => {
      await page.goto(`/iframe.html?id=${story.id}&viewMode=story&globals=theme:${theme}`);
      await expect(page.locator("#storybook-root > *").first()).toBeVisible();
      await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
      // Let overlays finish their enter animation and the PDF draw before checking.
      await page.waitForTimeout(400);
      const { violations } = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
        .analyze();
      expect(
        violations.map((v) => `${v.id} (${v.impact}): ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`),
      ).toEqual([]);
    });
  }
}

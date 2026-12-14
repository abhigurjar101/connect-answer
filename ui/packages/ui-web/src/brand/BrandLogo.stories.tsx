import type { Meta, StoryObj } from "@storybook/react-vite";

import { ArrowIcon, logoOnDark, logoOnLight } from "./BrandLogo";

// BrandLogo itself relies on site.css to pick a version, so the story shows each logo on the
// background it is made for.
const meta = { title: "Brand/Logo", parameters: { bare: true } } satisfies Meta;
export default meta;

export const Logos: StoryObj = {
  render: () => (
    <div style={{ display: "grid" }}>
      <div style={{ background: "var(--color-night)", padding: "var(--space-6)" }}>
        <img src={logoOnDark} alt="Connect Answer on dark" width="199" height="46" />
      </div>
      <div style={{ background: "var(--az-page)", padding: "var(--space-6)", color: "var(--color-accent)" }}>
        <img src={logoOnLight} alt="Connect Answer on light" width="199" height="46" /> <ArrowIcon />
      </div>
    </div>
  ),
};

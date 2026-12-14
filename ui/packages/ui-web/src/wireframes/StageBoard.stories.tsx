import type { Meta, StoryObj } from "@storybook/react-vite";

import { PageHeader } from "../Layout";

// Wireframe for the demo's stage board (designs/ui-screen-map.md, screen 1). Synthetic data.
const meta = { title: "Wireframes/Stage board" } satisfies Meta;
export default meta;

const stages = ["Receive", "Read", "Match", "Order", "Eligibility", "Qualify", "Ready"] as const;
type Card = { id: string; who: string; item: string; stage: (typeof stages)[number]; minutes: number; sure: boolean };
const cards: Card[] = [
  { id: "1", who: "A.S.", item: "CPAP E0601", stage: "Read", minutes: 2, sure: true },
  { id: "2", who: "J.D.", item: "Oxygen E1390", stage: "Match", minutes: 6, sure: false },
  { id: "3", who: "M.K.", item: "Nebulizer E0570", stage: "Eligibility", minutes: 11, sure: true },
  { id: "4", who: "R.P.", item: "Hospital bed E0260", stage: "Qualify", minutes: 19, sure: false },
  { id: "5", who: "L.T.", item: "CPAP E0601", stage: "Ready", minutes: 24, sure: true },
];
const kpis = [
  ["Faxes today", "42"],
  ["In progress", "9"],
  ["Needs you", "3"],
  ["No human touch", "71%"],
];
const feed = [
  "09:14 Read a referral for A.S.: 12 values, 1 to check",
  "09:13 Eligibility for M.K.: active, deductible met",
  "09:11 Asked a person to match J.D.: two records fit",
];

function Board() {
  return (
    <>
      <PageHeader title="Intake" subtitle="Stage board · updates live" />
      <dl style={{ display: "grid", gridTemplateColumns: "repeat(4, minmax(0, 1fr))", gap: "var(--space-3)", margin: "0 0 var(--space-4)" }}>
        {kpis.map(([label, value]) => (
          <div key={label} style={{ background: "var(--az-surface)", border: "1px solid var(--az-rule)", borderRadius: "var(--az-radius)", padding: "var(--space-3)" }}>
            <dt style={{ color: "var(--az-subtle)" }}>{label}</dt>
            <dd style={{ margin: 0, fontSize: "1.5rem", fontWeight: 600 }}>{value}</dd>
          </div>
        ))}
      </dl>
      <div style={{ display: "grid", gridTemplateColumns: "1fr 16rem", gap: "var(--space-4)" }}>
        {/* Scrolls sideways on narrow screens, so it takes keyboard focus. */}
        <div tabIndex={0} aria-label="Stages" role="group" style={{ display: "grid", gridTemplateColumns: `repeat(${stages.length}, minmax(8rem, 1fr))`, gap: "var(--space-2)", overflowX: "auto" }}>
          {stages.map((stage) => (
            <section key={stage} aria-label={stage} style={{ background: "var(--az-quiet)", borderRadius: "var(--az-radius)", padding: "var(--space-2)", minHeight: 240 }}>
              <h2 style={{ fontSize: "0.875rem", margin: "0 0 var(--space-2)" }}>{stage}</h2>
              <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: "var(--space-2)" }}>
                {cards
                  .filter((card) => card.stage === stage)
                  .map((card) => (
                    <li key={card.id} style={{ background: "var(--az-surface)", border: "1px solid var(--az-rule)", borderRadius: "var(--az-radius)", padding: "var(--space-2)", display: "grid", gap: "var(--space-1)" }}>
                      <strong>{card.who}</strong>
                      <span>{card.item}</span>
                      <span style={{ color: "var(--az-subtle)" }}>{card.minutes} min since received</span>
                      <span className="ws-chip" data-tone={card.sure ? "good" : "warn"}>
                        {card.sure ? "Sure" : "Check"}
                      </span>
                    </li>
                  ))}
              </ul>
            </section>
          ))}
        </div>
        <aside aria-label="What the AI did">
          <h2 style={{ fontSize: "0.875rem", marginTop: 0 }}>What the AI did</h2>
          <ol style={{ margin: 0, paddingLeft: "var(--space-4)", display: "grid", gap: "var(--space-2)" }}>
            {feed.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ol>
        </aside>
      </div>
    </>
  );
}

export const Default: StoryObj = { render: () => <Board /> };

import type { Meta, StoryObj } from "@storybook/react-vite";
import { useMemo, useState } from "react";

import { Button } from "../Button";
import { ConfirmDialog } from "../Dialog";
import { PageHeader, Tabs } from "../Layout";
import { PdfViewer, sampleHighlights, samplePdf } from "../PdfViewer";
import { SplitPane } from "../SplitPane";
import { useToast } from "../Toaster";

// Wireframe for the demo's review workspace (designs/ui-screen-map.md, screen 2). Synthetic data.
const meta = { title: "Wireframes/Review workspace" } satisfies Meta;
export default meta;

type Confidence = "high" | "medium" | "low";
const values: { id: string; label: string; value: string; confidence: Confidence; reason: string }[] = [
  { id: "member", label: "Member ID", value: "SYN-0001-TEST", confidence: "high", reason: "Printed clearly, matches the payer format" },
  { id: "item", label: "Item", value: "CPAP E0601", confidence: "medium", reason: "Code read; description partly covered" },
  { id: "dx", label: "Diagnosis", value: "G47.33", confidence: "low", reason: "Handwritten; two readings possible" },
];
const tone = (c: Confidence) => (c === "high" ? "good" : "warn");

function Fields({ active, onPick }: { active: string; onPick: (id: string) => void }) {
  const toast = useToast();
  const [rejecting, setRejecting] = useState(false);
  return (
    <div style={{ display: "grid", gap: "var(--space-4)", padding: "var(--space-4)", alignContent: "start" }}>
      <h2 style={{ margin: 0, fontSize: "1rem" }}>What was read</h2>
      <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: "var(--space-2)" }}>
        {values.map((item) => (
          <li key={item.id} style={{ display: "grid", gridTemplateColumns: "8rem 1fr auto", gap: "var(--space-2)", alignItems: "center" }}>
            <span>{item.label}</span>
            <Button tone={item.id === active ? "primary" : "secondary"} onClick={() => onPick(item.id)} aria-label={`${item.label}: ${item.value}, show on the fax`}>
              {item.value}
            </Button>
            <span className="ws-chip" data-tone={tone(item.confidence)} title={item.reason}>
              {item.confidence === "high" ? "Sure" : `Check (${item.confidence})`}
            </span>
          </li>
        ))}
      </ul>
      <section aria-label="AI decision" style={{ border: "1px solid var(--az-rule)", borderRadius: "var(--az-radius)", padding: "var(--space-3)", display: "grid", gap: "var(--space-2)" }}>
        <strong>Matched patient Alex Sample</strong>
        <span>Why: name, date of birth and member ID match one record.</span>
        <div style={{ display: "flex", gap: "var(--space-2)" }}>
          <Button onClick={() => toast.success("Approved")}>Approve</Button>
          <Button tone="secondary">Edit</Button>
          <Button tone="danger" onClick={() => setRejecting(true)}>Reject</Button>
        </div>
      </section>
      <ConfirmDialog
        open={rejecting}
        onOpenChange={setRejecting}
        title="Reject this match?"
        message="The fax goes back to Needs you for a person to match."
        confirmLabel="Reject"
        tone="danger"
        onConfirm={() => toast.success("Sent back to Needs you")}
      />
    </div>
  );
}

function Workspace() {
  const [active, setActive] = useState("member");
  const source = useMemo(() => ({ data: samplePdf() }), []);
  const review = (
    <div style={{ height: 560, border: "1px solid var(--az-rule)" }}>
      <SplitPane
        label="Resize fax and fields"
        start={<PdfViewer source={source} highlights={sampleHighlights} activeId={active} label="Referral fax, 1 page" />}
        end={<Fields active={active} onPick={setActive} />}
      />
    </div>
  );
  return (
    <>
      <PageHeader title="Referral from Dr. Pat Example" subtitle="Received 09:12 · Stage: read → match · 1 page" actions={<Button tone="secondary">Take</Button>} />
      <Tabs
        defaultValue="review"
        items={[
          { value: "review", label: "Review", content: review },
          { value: "patient", label: "Patient", content: <p>Patient form (screen 4).</p> },
          { value: "order", label: "Order", content: <p>Order form with the Insurance tab (screens 5 and 6).</p> },
          { value: "notes", label: "Notes", content: <p>Notes.</p> },
        ]}
      />
    </>
  );
}

export const Default: StoryObj = { render: () => <Workspace /> };

/**
 * UI polish step 5: dialogs, toasts, status chips and tabs in Classic and the new look, one above
 * the other, as chosen in Storybook: Blue header dialogs, Solid toasts, Soft chips, Underline tabs.
 * Synthetic values only.
 */
// The app loads these globally (app.css); the story loads them itself.
import "@fontsource-variable/inter";
import "../../app/workspace-look.css";
import "./classic.css";
import { Button, Tabs as KitTabs, useToast } from "@connect/ui-web";
import type { Meta, StoryObj } from "@storybook/react-vite";
import { CircleAlert, CircleCheck, Info, TriangleAlert, X } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { StatusChip } from "../components/StatusChip";
import { Tabs } from "../components/Tabs";

const meta = { title: "Polish/Dialogs, toasts, chips, tabs", parameters: { bare: true } } satisfies Meta;
export default meta;
type Story = StoryObj<typeof meta>;

function Look({ name, frame, children }: { name: string; frame: "classic" | "new"; children: ReactNode }) {
  return (
    <section aria-label={name} style={{ borderTop: "4px solid #1e1e1e" }}>
      <p style={{ margin: 0, padding: "6px 16px", background: "#1e1e1e", color: "#fff", font: "600 13px system-ui" }}>{name}</p>
      {frame === "classic" ? (
        <div className="ca-classic" style={{ display: "grid", gap: 20, minHeight: 0, padding: 16 }}>
          {children}
        </div>
      ) : (
        <div className="az">
          <div className="az-main" style={{ padding: 16 }}>
            <div className="ws-main" style={{ display: "grid", gap: 20 }}>
              {children}
            </div>
          </div>
        </div>
      )}
    </section>
  );
}

const Label = ({ children }: { children: ReactNode }) => <h2 style={{ margin: 0, font: "600 12px system-ui", color: "#5f6b7a" }}>{children}</h2>;

/** The dialogs as they open, drawn in place (the real ones float over a dimmed page). */
function ClassicDialog() {
  return (
    <div className="cc-dialog" role="group" aria-label="Classic dialog" style={{ width: 460 }}>
      <div className="cc-dialog-head">
        <h2>Delete insurance?</h2>
        <button type="button" className="cc-icon-button" aria-label="Close">
          <X size={18} aria-hidden />
        </button>
      </div>
      <div className="cc-dialog-body">Example Health Plan will be removed from this patient. This cannot be undone.</div>
      <div className="cc-dialog-actions">
        <button type="button" className="cc-btn cc-btn-stroked">Cancel</button>
        <button type="button" className="cc-btn cc-btn-warn">Delete</button>
      </div>
    </div>
  );
}

function NewLookDialog() {
  return (
    <div className="kit-dialog kit-dialog-md" role="group" aria-label="New look dialog" style={{ position: "static", width: 460, margin: 0 }}>
      <header className="kit-dialog-head">
        <h2 className="kit-dialog-title">Delete insurance?</h2>
        <button type="button" className="kit-icon-button" aria-label="Close">
          <X size={18} aria-hidden />
        </button>
      </header>
      <p className="kit-dialog-text">Example Health Plan will be removed from this patient. This cannot be undone.</p>
      <footer className="kit-dialog-foot">
        <Button tone="secondary">Cancel</Button>
        <Button tone="danger">Delete</Button>
      </footer>
    </div>
  );
}

const ICONS = { success: CircleCheck, error: CircleAlert, warning: TriangleAlert, info: Info };
const NOTICES = { success: "Patient saved.", error: "The payer could not be reached.", warning: "Prescription expires in 5 days.", info: "Eligibility check started." };

function ClassicToasts() {
  return (
    <div className="cc-toasts" style={{ position: "static", width: 340 }}>
      {(Object.keys(NOTICES) as (keyof typeof NOTICES)[]).map((tone) => {
        const Icon = ICONS[tone];
        return (
          <div key={tone} className="cc-toast" data-tone={tone}>
            <Icon size={18} aria-hidden />
            <p>{NOTICES[tone]}</p>
            <button type="button" aria-label="Close">
              <X size={16} aria-hidden />
            </button>
          </div>
        );
      })}
    </div>
  );
}

/** The new look's real toaster (bottom centre); notices close by themselves, so a button shows them again. */
function NewLookToasts() {
  const toast = useToast();
  const show = () => {
    toast.success(NOTICES.success);
    toast.error(NOTICES.error);
  };
  useEffect(show, []); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div>
      <Button tone="secondary" onClick={show}>
        Show toasts again
      </Button>
      <p className="ws-hint">They appear at the bottom centre. The new look has only success and error notices.</p>
    </div>
  );
}

function Page() {
  const [tab, setTab] = useState("info");
  return (
    // Storybook's preview already wraps every story in the kit's ToastProvider.
    <>
      <div>
        <Look name="Classic" frame="classic">
          <Label>Tabs</Label>
          <Tabs
            label="Patient"
            value={tab}
            onChange={setTab}
            items={[
              { id: "info", label: "Patient Info", content: <p style={{ margin: 0 }}>Patient tab content.</p> },
              { id: "ins", label: "Insurance", content: <p style={{ margin: 0 }}>Insurance tab content.</p> },
              { id: "docs", label: "Documents", content: <p style={{ margin: 0 }}>Documents tab content.</p> },
            ]}
          />
          <Label>Status chips</Label>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <StatusChip status="Active" />
            <StatusChip status="Pending" tone="warning" />
            <StatusChip status="Denied" tone="error" />
            <StatusChip status="Submitted" tone="info" />
            <StatusChip status="Primary" tone="blue" />
            <StatusChip status="Draft" tone="neutral" />
          </div>
          <Label>Dialog</Label>
          <ClassicDialog />
          <Label>Toasts</Label>
          <ClassicToasts />
        </Look>
        <Look name="New look" frame="new">
          <Label>Tabs</Label>
          <KitTabs
            defaultValue="info"
            items={[
              { value: "info", label: "Patient info", content: <p style={{ margin: 0 }}>Patient tab content.</p> },
              { value: "ins", label: "Insurance", content: <p style={{ margin: 0 }}>Insurance tab content.</p> },
              { value: "docs", label: "Documents", content: <p style={{ margin: 0 }}>Documents tab content.</p> },
            ]}
          />
          <Label>Status chips</Label>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <span className="ws-chip" data-tone="good">Active</span>
            <span className="ws-chip" data-tone="warn">Pending</span>
            <span className="ws-chip" data-tone="accent">Primary</span>
            <span className="ws-chip" data-tone="quiet">Draft</span>
            <span className="ws-chip">Plain</span>
          </div>
          <Label>Dialog</Label>
          <NewLookDialog />
          <Label>Toasts</Label>
          <NewLookToasts />
        </Look>
      </div>
    </>
  );
}

export const All: Story = { render: () => <Page /> };

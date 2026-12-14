import { EnterpriseDataGrid, useLocalPaging, type SortState } from "@connect/data-grid";
import {
  Accordion,
  Button,
  Checkbox,
  ComboboxField,
  CommandPalette,
  ConfirmDialog,
  Dialog,
  EmptyState,
  Menu,
  PageHeader,
  Popover,
  SelectField,
  Skeleton,
  SplitPane,
  Switch,
  Tabs,
  Tooltip,
  useCommandPaletteShortcut,
  useTheme,
  useToast,
  type Option,
} from "@connect/ui-web";
import { PdfViewer, sampleHighlights, samplePdf } from "@connect/ui-web/pdf";
import { Ellipsis, FilePlus, House, Info } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";


/* Synthetic data only: the gallery never shows a real record. */
const payers: Option[] = ["Example Health Plan", "Sample Medicare", "Test Medicaid", "Demo Commercial"].map((label, index) => ({
  value: `payer-${index}`,
  label,
}));
const codes: Option[] = ["E0601 CPAP", "E1390 Oxygen concentrator", "K0001 Wheelchair", "E0570 Nebulizer", "E0260 Hospital bed"].map(
  (label) => ({ value: label.split(" ")[0]!, label }),
);

interface Row {
  id: string;
  fax: string;
  stage: string;
  received: string;
}
const rows: Row[] = Array.from({ length: 42 }, (_, index) => ({
  id: `F-${1000 + index}`,
  fax: `Synthetic referral ${index + 1}`,
  stage: ["Received", "Read", "Matched", "Eligibility", "Ready"][index % 5]!,
  received: `2026-12-${String((index % 14) + 1).padStart(2, "0")}`,
}));

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="kit-gallery-section" aria-labelledby={`kit-${title}`}>
      <h2 id={`kit-${title}`} className="kit-gallery-title">
        {title}
      </h2>
      <div className="kit-gallery-row">{children}</div>
    </section>
  );
}

/** Every kit component in one place, in both themes, for review and for the axe check. */
export function KitPage() {
  const { preference, setPreference } = useTheme();
  const toast = useToast();
  const [dialog, setDialog] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [palette, setPalette] = useState(false);
  const [payer, setPayer] = useState<string | null>(null);
  const [physician, setPhysician] = useState<Option | null>(null);
  const [items, setItems] = useState<Option[]>([]);
  const [checked, setChecked] = useState(true);
  const [on, setOn] = useState(false);
  const [active, setActive] = useState<string>("member");
  const [sort, setSort] = useState<SortState>({ key: "received", direction: "desc" });
  const sorted = useMemo(() => {
    const copy = [...rows].sort((a, b) => (a[sort.key as keyof Row] < b[sort.key as keyof Row] ? -1 : 1));
    return sort.direction === "desc" ? copy.reverse() : copy;
  }, [sort]);
  const { visible, total, paging, setPaging } = useLocalPaging(sorted, 10);
  const pdf = useMemo(() => ({ data: samplePdf() }), []);
  useCommandPaletteShortcut(setPalette);

  return (
    <div className="kit-gallery">
      <PageHeader
        title="Component kit"
        subtitle="The shared components for new screens. Synthetic data only."
        actions={
          <>
            <SelectField
              label="Theme"
              options={[
                { value: "light", label: "Light" },
                { value: "dark", label: "Dark" },
                { value: "system", label: "Follow the system" },
              ]}
              value={preference}
              onValueChange={(next) => next && setPreference(next as typeof preference)}
            />
            <Button tone="secondary" onClick={() => setPalette(true)}>
              Command palette (Ctrl+K)
            </Button>
          </>
        }
      />

      <Section title="Buttons">
        <Button>Save</Button>
        <Button tone="secondary">Cancel</Button>
        <Button tone="danger">Delete</Button>
        <Button pending>Saving</Button>
        <Tooltip label="Opens the record in a new view">
          <button type="button" className="kit-icon-button" aria-label="About this record">
            <Info size={16} aria-hidden />
          </button>
        </Tooltip>
        <Menu
          trigger={
            <button type="button" className="kit-icon-button" aria-label="More actions">
              <Ellipsis size={16} aria-hidden />
            </button>
          }
          items={[
            { label: "Open", onSelect: () => toast.success("Open chosen") },
            { label: "Assign to me", onSelect: () => toast.success("Assigned") },
            { label: "Delete", danger: true, onSelect: () => setConfirm(true) },
          ]}
        />
        <Popover trigger={<Button tone="secondary">Filters</Button>} title="Filter faxes">
          <Checkbox label="Only mine" checked={checked} onCheckedChange={setChecked} />
        </Popover>
      </Section>

      <Section title="Dialogs and toasts">
        <Button tone="secondary" onClick={() => setDialog(true)}>
          Open dialog
        </Button>
        <Button tone="secondary" onClick={() => setConfirm(true)}>
          Confirm a delete
        </Button>
        <Button tone="secondary" onClick={() => toast.success("Saved")}>
          Show a toast
        </Button>
      </Section>

      <Section title="Form controls">
        <div className="kit-gallery-form">
          <SelectField label="Payer" options={payers} value={payer} onValueChange={setPayer} hint="Short fixed lists" />
          <ComboboxField
            label="Ordering physician"
            options={payers.map((option) => ({ ...option, label: `Dr. ${option.label.split(" ")[0]}` }))}
            value={physician}
            onValueChange={setPhysician}
            placeholder="Type to search"
          />
          <ComboboxField
            multiple
            label="HCPCS codes"
            options={codes}
            value={items}
            onValueChange={setItems}
            placeholder="Add codes"
            error={items.length === 0 ? "Pick at least one code" : undefined}
          />
          <Checkbox label="Prescription received" checked={checked} onCheckedChange={setChecked} />
          <Switch label="Notify me when eligibility returns" checked={on} onCheckedChange={setOn} />
        </div>
      </Section>

      <Section title="Tabs and sections">
        <div className="kit-gallery-wide">
          <Tabs
            items={[
              { value: "patient", label: "Patient", content: <p>Patient details go here.</p> },
              { value: "order", label: "Order", content: <p>Order lines go here.</p> },
              { value: "policy", label: "Policy", content: <p>Coverage and eligibility go here.</p> },
            ]}
          />
          <Accordion
            defaultOpen={["rx"]}
            items={[
              { value: "rx", title: "Prescription", content: <p>Signed, dated, within 12 months.</p> },
              { value: "f2f", title: "Face-to-face visit", content: <p>Within six months before the order.</p> },
            ]}
          />
        </div>
      </Section>

      <Section title="Loading and empty states">
        <div className="kit-gallery-wide">
          <Skeleton width="60%" />
          <Skeleton width="40%" />
          <Skeleton height={48} />
          <EmptyState
            title="No faxes waiting"
            message="New faxes appear here as soon as they arrive."
            action={<Button tone="secondary">Upload a document</Button>}
          />
        </div>
      </Section>

      <Section title="Grid">
        <div className="kit-gallery-wide">
          <EnterpriseDataGrid<Row>
            caption="Faxes"
            columns={[
              { key: "id", header: "Fax", render: (row) => row.id, sortKey: "id" },
              { key: "fax", header: "Document", render: (row) => row.fax },
              { key: "stage", header: "Stage", render: (row) => row.stage, sortKey: "stage" },
              { key: "received", header: "Received", render: (row) => row.received, sortKey: "received", align: "end" },
            ]}
            rows={visible}
            rowKey={(row) => row.id}
            total={total}
            paging={paging}
            onPaging={setPaging}
            sort={sort}
            onSort={setSort}
            empty="No faxes"
          />
        </div>
      </Section>

      <Section title="Document review (split pane and PDF)">
        <div className="kit-gallery-split">
          <SplitPane
            label="Resize document and fields"
            start={<PdfViewer source={pdf} highlights={sampleHighlights} activeId={active} label="Synthetic referral, 1 page" />}
            end={
              <div className="kit-gallery-fields">
                {sampleHighlights.map((item) => (
                  <Button key={item.id} tone={item.id === active ? "primary" : "secondary"} onClick={() => setActive(item.id)}>
                    {item.label}
                  </Button>
                ))}
              </div>
            }
          />
        </div>
      </Section>

      <Dialog
        open={dialog}
        onOpenChange={setDialog}
        title="Edit patient"
        description="Changes are saved to the patient record."
        footer={
          <>
            <Button tone="secondary" onClick={() => setDialog(false)}>
              Cancel
            </Button>
            <Button onClick={() => setDialog(false)}>Save</Button>
          </>
        }
      >
        <SelectField label="Payer" options={payers} value={payer} onValueChange={setPayer} />
      </Dialog>
      <ConfirmDialog
        open={confirm}
        onOpenChange={setConfirm}
        title="Delete this fax?"
        message="The fax and its pages are removed. This cannot be undone."
        confirmLabel="Delete"
        tone="danger"
        onConfirm={() => new Promise((done) => setTimeout(done, 600))}
      />
      <CommandPalette
        open={palette}
        onOpenChange={setPalette}
        commands={[
          { id: "home", label: "Go to overview", group: "Go to", icon: <House size={16} aria-hidden />, run: () => undefined },
          { id: "new", label: "New intake case", group: "Create", icon: <FilePlus size={16} aria-hidden />, run: () => undefined },
          { id: "dark", label: "Switch to dark theme", group: "Theme", run: () => setPreference("dark") },
          { id: "light", label: "Switch to light theme", group: "Theme", run: () => setPreference("light") },
        ]}
      />
    </div>
  );
}

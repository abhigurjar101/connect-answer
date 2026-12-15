/**
 * UI polish: every control the demo screens use, as they look today, in Classic and in the
 * new look one above the other. Each polish step changes these and is judged here first.
 * Step 1 (font): Inter in both looks. Step 1b: Compact sizes in both looks. Step 2: Solid buttons, 6px corners, each look's own blue. Step 3: Boxed fields, grey labels. Step 4: Soft header grid. Synthetic values only.
 */
// The app loads these globally (app.css); the story loads them itself.
import "@fontsource-variable/inter";
import "../../app/workspace-look.css";
import "./classic.css";
import "../modules/patients-orders/patients/patients.css";
import "../modules/patients-orders/shared/po.css";

import { Button, Checkbox as KitCheckbox, ComboboxField, Field, SelectField as KitSelect, Switch, Tabs as KitTabs, type Option as KitOption } from "@connect/ui-web";
import { EnterpriseDataGrid, useLocalPaging } from "@connect/data-grid";
import type { Meta, StoryObj } from "@storybook/react-vite";
import { Pencil, Plus, Printer, Trash2 } from "lucide-react";
import { useState, type ReactNode } from "react";

import { AddressBlock, EMPTY_ADDRESS } from "../components/AddressBlock";
import { DataGrid, type GridColumn } from "../components/DataGrid";
import { Checkbox, DateField, FormGrid, SelectField, TextArea, TextField } from "../components/Fields";
import { FileUpload } from "../components/FileUpload";
import { StatusChip } from "../components/StatusChip";
import { Tabs } from "../components/Tabs";

const meta = { title: "Polish/All controls", parameters: { bare: true } } satisfies Meta;
export default meta;
type Story = StoryObj<typeof meta>;

const GENDERS = [
  { value: "f", label: "Female" },
  { value: "m", label: "Male" },
  { value: "u", label: "Unknown" },
];
const PAYERS = [
  { value: "p1", label: "Example Health Plan" },
  { value: "p2", label: "Sample Medicare" },
  { value: "p3", label: "Test Medicaid" },
];
const DOCTORS = [
  { value: "d1", label: "Dr. Avery Example" },
  { value: "d2", label: "Dr. Jordan Sample" },
];
const PRIORITIES = [
  { value: "1", label: "Primary" },
  { value: "2", label: "Secondary" },
  { value: "3", label: "Tertiary" },
];

/** One look's half of the page: a heading strip, then that look's own frame. */
function Look({ name, frame, children }: { name: string; frame: "classic" | "new"; children: ReactNode }) {
  return (
    <section aria-label={name} style={{ borderTop: "4px solid #1e1e1e" }}>
      <p style={{ margin: 0, padding: "6px 16px", background: "#1e1e1e", color: "#fff", font: "600 13px system-ui" }}>{name}</p>
      {frame === "classic" ? (
        <div className="ca-classic" style={{ display: "block", minHeight: 0, padding: 16 }}>
          {children}
        </div>
      ) : (
        <div className="az">
          <div className="az-main" style={{ padding: 16 }}>
            <div className="ws-main" style={{ display: "grid", gap: 16 }}>
              {children}
            </div>
          </div>
        </div>
      )}
    </section>
  );
}

/** Controls one look has and the other has not, so the gap is seen, not guessed. */
function Gap({ children }: { children: ReactNode }) {
  return <p style={{ margin: "4px 0 0", color: "#5f5f5f", font: "italic 12px system-ui" }}>{children}</p>;
}

/** Every button kind and state the demo screens use, in one row per look. */
function ClassicButtons() {
  return (
    <div style={{ display: "grid", gap: 12 }}>
      <div className="cc-title-panel">
        <h1>On the blue title bar</h1>
        <span className="cc-title-space" />
        <div className="cc-title-actions">
          <button type="button" className="cc-btn">
            <Pencil size={14} aria-hidden /> Edit
          </button>
        </div>
      </div>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
        <button type="button" className="cc-btn">Save</button>
        <button type="button" className="cc-btn cc-btn-stroked">Cancel</button>
        <button type="button" className="cc-btn cc-btn-accent">
          <Plus size={14} aria-hidden /> New Order
        </button>
        <button type="button" className="cc-btn cc-btn-warn">Delete</button>
        <button type="button" className="cc-btn" disabled>Disabled</button>
        <button type="button" className="cc-btn cc-btn-stroked" disabled>Disabled</button>
        <button type="button" className="cc-icon-button" aria-label="Print" title="Print">
          <Printer size={16} aria-hidden />
        </button>
        <button type="button" className="cc-icon-button" aria-label="Edit" title="Edit">
          <Pencil size={16} aria-hidden />
        </button>
        <button type="button" className="po-link">Link button</button>
      </div>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
        <span className="cc-field-label">Small, in table rows:</span>
        <button type="button" className="cc-btn po-small">Verify</button>
        <button type="button" className="cc-btn cc-btn-stroked po-small">View</button>
        <button type="button" className="cc-btn cc-btn-accent po-small">Add</button>
      </div>
    </div>
  );
}

function NewLookButtons() {
  return (
    <div style={{ display: "grid", gap: 12 }}>
      <div className="ws-actions">
        <Button>Save</Button>
        <Button tone="secondary">Cancel</Button>
        <Button tone="danger">Delete</Button>
        <Button disabled>Disabled</Button>
        <Button tone="secondary" disabled>
          Disabled
        </Button>
        <Button pending>Saving</Button>
        <Button tone="secondary">
          <Pencil size={14} aria-hidden /> Edit
        </Button>
        <button type="button" className="ws-link">
          Link button
        </button>
      </div>
      <Gap>No accent (orange), icon-only or small button in the new look kit; nothing is added to it.</Gap>
    </div>
  );
}

function ClassicForm() {
  const [address, setAddress] = useState(EMPTY_ADDRESS);
  const [tab, setTab] = useState("info");
  const fields = (
    <>
      <FormGrid>
        <TextField label="First Name" required defaultValue="Avery" />
        <TextField label="Last Name" required defaultValue="Sample" />
        <DateField label="Date of Birth" defaultValue="1980-04-12" />
        <SelectField label="Gender" placeholder="Select" options={GENDERS} defaultValue="f" />
        <SelectField label="Payer" placeholder="Select" options={PAYERS} error="Pick a payer" />
        <TextField label="Member ID" hint="As on the card" defaultValue="SYN-0001" />
        <TextField label="Phone" type="tel" defaultValue="555-010-0000" />
        <TextField label="Referral Source" disabled defaultValue="Website" />
        <SelectField label="Ordering Doctor" placeholder="Select" options={DOCTORS} />
      </FormGrid>
      <TextArea label="Notes" rows={3} defaultValue="Prefers morning calls." />
      <div style={{ display: "flex", gap: 24, flexWrap: "wrap", margin: "8px 0" }}>
        <Checkbox label="Prescription Received" defaultChecked />
        <Checkbox label="Disabled Option" disabled />
        <fieldset style={{ display: "flex", gap: 12, border: 0, margin: 0, padding: 0 }}>
          <legend className="cc-field-label">Priority</legend>
          {PRIORITIES.map((p) => (
            <label key={p.value} className="cc-check">
              <input type="radio" name="classic-priority" defaultChecked={p.value === "1"} />
              <span>{p.label}</span>
            </label>
          ))}
        </fieldset>
      </div>
      <Gap>No on/off switch in Classic; the new look has one.</Gap>
    </>
  );
  return (
    <>
      <div className="cc-title-panel">
        <h1>Patient</h1>
        <span className="cc-title-space" />
        <div className="cc-title-actions">
          <button type="button" className="cc-btn">
            <Pencil size={14} aria-hidden /> Edit
          </button>
        </div>
      </div>
      <Tabs
        label="Patient"
        value={tab}
        onChange={setTab}
        items={[
          { id: "info", label: "Patient Info", content: fields },
          { id: "ins", label: "Insurance", content: <p>Insurance tab content.</p> },
          { id: "docs", label: "Documents", content: <p>Documents tab content.</p> },
        ]}
      />
      <h2 className="cc-field-label" style={{ marginTop: 16 }}>Address</h2>
      <AddressBlock value={address} onChange={setAddress} showTimezone />
      <h2 className="cc-field-label" style={{ marginTop: 16 }}>Documents</h2>
      <FileUpload onFiles={() => undefined} accept=".pdf,.png" label="Drop files here or click to browse" />
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginTop: 16 }}>
        <button type="button" className="cc-btn">Save</button>
        <button type="button" className="cc-btn cc-btn-stroked">Cancel</button>
        <button type="button" className="cc-btn cc-btn-accent">New Order</button>
        <button type="button" className="cc-btn cc-btn-warn">Delete</button>
        <button type="button" className="cc-btn" disabled>Disabled</button>
        <button type="button" className="cc-icon-button" aria-label="Print" title="Print">
          <Printer size={16} aria-hidden />
        </button>
        <button type="button" className="po-link">Link button</button>
        <StatusChip status="Active" />
        <StatusChip status="Pending" tone="warning" />
        <StatusChip status="Denied" tone="error" />
        <StatusChip status="New" tone="info" />
      </div>
    </>
  );
}

function NewLookForm() {
  const [gender, setGender] = useState<string | null>("f");
  const [payer, setPayer] = useState<string | null>(null);
  const [doctor, setDoctor] = useState<KitOption | null>(null);
  const [rx, setRx] = useState(true);
  const [notify, setNotify] = useState(false);
  const grid = { display: "grid", gap: 12, gridTemplateColumns: "repeat(auto-fill, minmax(220px, 1fr))" } as const;
  const fields = (
    <div style={{ display: "grid", gap: 12 }}>
      <div style={grid}>
        <Field id="nl-first" label="First name" required defaultValue="Avery" />
        <Field id="nl-last" label="Last name" required defaultValue="Sample" />
        <Field id="nl-dob" label="Date of birth" type="date" defaultValue="1980-04-12" />
        <KitSelect label="Gender" options={GENDERS} value={gender} onValueChange={setGender} />
        <KitSelect label="Payer" options={PAYERS} value={payer} onValueChange={setPayer} error="Pick a payer" />
        <Field id="nl-member" label="Member ID" hint="As on the card" defaultValue="SYN-0001" />
        <Field id="nl-phone" label="Phone" type="tel" defaultValue="555-010-0000" />
        <Field id="nl-ref" label="Referral source" disabled defaultValue="Website" />
        <ComboboxField label="Ordering doctor" options={DOCTORS} value={doctor} onValueChange={setDoctor} placeholder="Type to search" />
      </div>
      <div className="ws-field">
        <label htmlFor="nl-notes">Notes</label>
        <textarea id="nl-notes" rows={3} defaultValue="Prefers morning calls." />
      </div>
      <div style={{ display: "flex", gap: 24, flexWrap: "wrap" }}>
        <KitCheckbox label="Prescription received" checked={rx} onCheckedChange={setRx} />
        <KitCheckbox label="Disabled option" checked={false} onCheckedChange={() => undefined} disabled />
        <Switch label="Notify me when eligibility returns" checked={notify} onCheckedChange={setNotify} />
        <fieldset style={{ display: "flex", gap: 12, border: 0, margin: 0, padding: 0 }}>
          <legend className="kit-label">Priority</legend>
          {PRIORITIES.map((p) => (
            <label key={p.value} className="kit-toggle">
              <input type="radio" name="new-priority" defaultChecked={p.value === "1"} />
              {p.label}
            </label>
          ))}
        </fieldset>
      </div>
      <Gap>No textarea, date, radio, address or file-upload component in the new look kit: plain markup is shown.</Gap>
    </div>
  );
  return (
    <>
      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
        <h1 style={{ margin: 0 }}>Patient</h1>
        <span style={{ flex: 1 }} />
        <Button tone="secondary">
          <Pencil size={14} aria-hidden /> Edit
        </Button>
      </div>
      <KitTabs
        defaultValue="info"
        items={[
          { value: "info", label: "Patient info", content: fields },
          { value: "ins", label: "Insurance", content: <p>Insurance tab content.</p> },
          { value: "docs", label: "Documents", content: <p>Documents tab content.</p> },
        ]}
      />
      <div className="ws-actions">
        <Button>Save</Button>
        <Button tone="secondary">Cancel</Button>
        <Button tone="danger">Delete</Button>
        <Button disabled>Disabled</Button>
        <Button pending>Saving</Button>
        <button type="button" className="ws-link">
          Link button
        </button>
        <span className="ws-chip">Active</span>
        <span className="ws-chip">Pending</span>
      </div>
      <Gap>No accent (orange) button, icon-only button or coloured status chip in the new look kit.</Gap>
    </>
  );
}

export const Buttons: Story = {
  render: () => (
    <>
      <Look name="Classic" frame="classic">
        <ClassicButtons />
      </Look>
      <Look name="New look" frame="new">
        <NewLookButtons />
      </Look>
    </>
  ),
};

export const Form: Story = {
  render: () => (
    <>
      <Look name="Classic" frame="classic">
        <ClassicForm />
      </Look>
      <Look name="New look" frame="new">
        <NewLookForm />
      </Look>
    </>
  ),
};

/* Tables: a read-only list grid and an editable table (one insurance per row). */

interface Patient {
  id: string;
  name: string;
  dob: string;
  payer: string;
  status: string;
  balance: number;
}
const PATIENTS: Patient[] = [
  ["Avery Sample", "Example Health Plan", "Active", 120],
  ["Jordan Example", "Sample Medicare", "Pending", 0],
  ["Riley Test", "Test Medicaid", "Active", 45.5],
  ["Casey Demo", "Example Health Plan", "Inactive", 310],
  ["Morgan Synthetic", "Sample Medicare", "Active", 12.25],
  ["Taylor Placeholder", "Test Medicaid", "Pending", 0],
].map(([name, payer, status, balance], i) => ({
  id: `P-${1001 + i}`,
  name: name as string,
  dob: `19${70 + i}-0${(i % 9) + 1}-1${i}`,
  payer: payer as string,
  status: status as string,
  balance: balance as number,
}));
const money = (n: number) => n.toLocaleString("en-US", { style: "currency", currency: "USD" });

const CLASSIC_COLUMNS: GridColumn<Patient>[] = [
  { id: "id", header: "Patient ID" },
  { id: "name", header: "Name" },
  { id: "dob", header: "Date of Birth" },
  { id: "payer", header: "Payer" },
  { id: "status", header: "Status", cell: (row) => <StatusChip status={row.status} /> },
  { id: "balance", header: "Balance", align: "right", cell: (row) => money(row.balance) },
];

interface Line {
  key: number;
  priority: string;
  payer: string;
  member: string;
  from: string;
  active: boolean;
}
const LINES: Line[] = [
  { key: 1, priority: "1", payer: "p1", member: "SYN-0001", from: "2026-01-01", active: true },
  { key: 2, priority: "2", payer: "p2", member: "SYN-0002", from: "2026-03-15", active: false },
];

/** The same editable rows for both looks; `classic` picks the frame's table and buttons. */
function LinesTable({ classic }: { classic: boolean }) {
  const [lines, setLines] = useState(LINES);
  const set = (key: number, patch: Partial<Line>) => setLines((all) => all.map((l) => (l.key === key ? { ...l, ...patch } : l)));
  const add = () => setLines((all) => [...all, { key: Date.now(), priority: "3", payer: "", member: "", from: "", active: true }]);
  return (
    <div className={classic ? undefined : "ws-table-wrap"}>
      <table className={classic ? "pt-table" : "ws-table"} aria-label={`${classic ? "Classic" : "New look"} insurance lines`}>
        <thead>
          <tr>
            <th>Priority</th>
            <th>Payer</th>
            <th>Member ID</th>
            <th>Effective From</th>
            <th>Active</th>
            <th>Action</th>
          </tr>
        </thead>
        <tbody>
          {lines.map((line, i) => (
            <tr key={line.key}>
              <td>
                <select aria-label={`Priority, row ${i + 1}`} value={line.priority} onChange={(e) => set(line.key, { priority: e.target.value })}>
                  {PRIORITIES.map((p) => (
                    <option key={p.value} value={p.value}>
                      {p.label}
                    </option>
                  ))}
                </select>
              </td>
              <td>
                <select aria-label={`Payer, row ${i + 1}`} value={line.payer} onChange={(e) => set(line.key, { payer: e.target.value })}>
                  <option value="">Select</option>
                  {PAYERS.map((p) => (
                    <option key={p.value} value={p.value}>
                      {p.label}
                    </option>
                  ))}
                </select>
              </td>
              <td>
                <input aria-label={`Member ID, row ${i + 1}`} value={line.member} onChange={(e) => set(line.key, { member: e.target.value })} />
              </td>
              <td>
                <input type="date" aria-label={`Effective from, row ${i + 1}`} value={line.from} onChange={(e) => set(line.key, { from: e.target.value })} />
              </td>
              <td>
                <input type="checkbox" aria-label={`Active, row ${i + 1}`} checked={line.active} onChange={(e) => set(line.key, { active: e.target.checked })} />
              </td>
              <td>
                {classic ? (
                  <button type="button" className="cc-icon-button" aria-label={`Delete row ${i + 1}`} title="Delete" onClick={() => setLines((all) => all.filter((l) => l.key !== line.key))}>
                    <Trash2 size={14} aria-hidden />
                  </button>
                ) : (
                  <Button tone="secondary" aria-label={`Delete row ${i + 1}`} onClick={() => setLines((all) => all.filter((l) => l.key !== line.key))}>
                    <Trash2 size={14} aria-hidden />
                  </Button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {classic ? (
        <button type="button" className="cc-btn cc-btn-stroked" style={{ marginTop: 8 }} onClick={add}>
          <Plus size={14} aria-hidden /> Add Insurance
        </button>
      ) : (
        <div style={{ marginTop: 8 }}>
          <Button tone="secondary" onClick={add}>
            <Plus size={14} aria-hidden /> Add insurance
          </Button>
        </div>
      )}
    </div>
  );
}

function NewLookGrid() {
  const { visible, total, paging, setPaging } = useLocalPaging(PATIENTS, 10);
  return (
    <EnterpriseDataGrid<Patient>
      caption="Patients"
      columns={[
        { key: "id", header: "Patient ID", render: (row) => row.id },
        { key: "name", header: "Name", render: (row) => row.name },
        { key: "dob", header: "Date of birth", render: (row) => row.dob },
        { key: "payer", header: "Payer", render: (row) => row.payer },
        { key: "status", header: "Status", render: (row) => <span className="ws-chip">{row.status}</span> },
        { key: "balance", header: "Balance", render: (row) => money(row.balance), align: "end" },
      ]}
      rows={visible}
      rowKey={(row) => row.id}
      total={total}
      paging={paging}
      onPaging={setPaging}
      empty="No patients"
    />
  );
}

export const Tables: Story = {
  render: () => (
    <>
      <Look name="Classic" frame="classic">
        <DataGrid label="Patients" columns={CLASSIC_COLUMNS} rows={PATIENTS} rowKey={(row) => row.id} />
        <h2 className="cc-field-label" style={{ marginTop: 16 }}>Insurance (editable table)</h2>
        <LinesTable classic />
      </Look>
      <Look name="New look" frame="new">
        <NewLookGrid />
        <h2 style={{ margin: 0, fontSize: 14 }}>Insurance (editable table)</h2>
        <LinesTable classic={false} />
      </Look>
    </>
  ),
};

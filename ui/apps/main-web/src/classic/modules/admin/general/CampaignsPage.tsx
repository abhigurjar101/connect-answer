import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import {
  addProgram,
  deactivateProgram,
  ENROLMENT_STATUS,
  fetchCycles,
  fetchEnrolments,
  fetchPrograms,
  fetchQuestionSets,
  fetchSummary,
  moveMany,
  reactivateProgram,
  saveProgram,
  saveQuestionSet,
  type Cycle,
  type Enrolment,
  type Program,
  type ProgramItem,
  type QuestionSet,
} from "../../../../features/resupply/api";
import { MESSAGE_STATUS, fetchMessages, type Message } from "../../../../features/messaging/api";
import { putRecord, recordText } from "../../../../features/reference/records";
import {
  Card,
  DataGrid,
  Dialog,
  FormGrid,
  LoadState,
  SelectField,
  Tabs,
  TextArea,
  TextField,
  useClassicAccess,
  useConfirm,
  type GridColumn,
} from "../../../components";
import "../admin.css";
import { GridButtons, activeLabel, formatDate, formatDateTime, useAdminAction, useTenantId, words } from "../shared";
import { recordsKey, useRecordRow } from "../other/RecordGrid";

/**
 * The old "Campaign & Outreach" page: tabs Campaign Dashboard, Campaign Configuration and
 * Campaign Template. A campaign is the resupply module's program; opening one shows its
 * "General Information" and its "Eligible Patients" (the program's enrolments, with
 * "Unsubscribe All" and "Bulk Action"), its "Errors" (cycles held for review) and its
 * "Reminder Notifications" (the texts and emails its cycles sent or will send). The old
 * form's description, order history months and notification time are the program's
 * setup record. The templates are the resupply question sets.
 */

const programsKey = (tenantId: string) => ["classic", "admin", "resupply-programs", tenantId];
const setsKey = (tenantId: string) => ["classic", "admin", "question-sets", tenantId];

export function CampaignsPage() {
  return (
    <div className="ca-admin-page">
      <Tabs
        label="Campaign & Outreach"
        items={[
          { id: "dashboard", label: "Campaign Dashboard", content: <CampaignDashboard /> },
          { id: "configuration", label: "Campaign Configuration", content: <CampaignList /> },
          { id: "template", label: "Campaign Template", content: <CampaignTemplates /> },
        ]}
      />
    </div>
  );
}

function CampaignDashboard() {
  const tenantId = useTenantId();
  const summary = useQuery({ queryKey: ["classic", "admin", "resupply-summary", tenantId], queryFn: () => fetchSummary(tenantId) });
  const figures = summary.data
    ? [
        { label: "Due This Week", value: summary.data.due_week },
        { label: "Due This Month", value: summary.data.due_month },
        { label: "Waiting On Order", value: summary.data.waiting_order },
        { label: "Needs Review", value: summary.data.review },
      ]
    : [];
  return (
    <LoadState loading={summary.isPending} error={summary.error} onRetry={() => void summary.refetch()}>
      <GridButtons>
        <button type="button" className="cc-btn cc-btn-stroked" disabled={!summary.data} onClick={() => window.print()}>
          Download Pdf
        </button>
      </GridButtons>
      <div className="cc-buckets">
        {figures.map((figure) => (
          <div key={figure.label} className="cc-card cc-bucket" aria-label={`${figure.label}: ${figure.value}`}>
            <span className="cc-bucket-count">{figure.value}</span>
            <span className="cc-bucket-label">{figure.label}</span>
          </div>
        ))}
      </div>
    </LoadState>
  );
}

function CampaignList() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const programs = useQuery({
    queryKey: programsKey(tenantId),
    queryFn: () => fetchPrograms(tenantId, { include_inactive: true, limit: 500 }),
  });
  const [open, setOpen] = useState<Program | "new" | null>(null);

  const columns: GridColumn<Program>[] = [
    { id: "status", header: "Status", value: (row) => activeLabel(row.active) },
    { id: "id", header: "Id", value: (row) => row.id.slice(0, 8), hidden: true },
    { id: "type", header: "Campaign Type", value: () => "Resupply" },
    { id: "name", header: "Campaign Name" },
    { id: "created_at", header: "Created On", value: (row) => formatDate(row.created_at) },
  ];

  if (open) return <CampaignTab program={open === "new" ? null : open} onBack={() => setOpen(null)} />;
  return (
    <LoadState loading={programs.isPending} error={programs.error} onRetry={() => void programs.refetch()}>
      <DataGrid
        label="Campaigns"
        columns={columns}
        rows={programs.data?.rows ?? []}
        rowKey={(row) => row.id}
        onRowClick={setOpen}
        storageKey="admin-campaigns"
        toolbar={
          access.canWrite("resupply.settings.change") ? (
            <GridButtons>
              <button type="button" className="cc-btn" onClick={() => setOpen("new")}>
                Add Campaign
              </button>
            </GridButtons>
          ) : undefined
        }
      />
    </LoadState>
  );
}

function CampaignTab({ program, onBack }: { program: Program | null; onBack: () => void }) {
  return (
    <>
      <GridButtons>
        <button type="button" className="cc-btn cc-btn-stroked" onClick={onBack}>
          Back
        </button>
        <strong>{program ? program.name : "Add Campaign"}</strong>
      </GridButtons>
      <Tabs
        label="Campaign"
        items={[
          { id: "info", label: "General Information", content: <CampaignForm program={program} onSaved={onBack} /> },
          { id: "eligible", label: "Eligible Patients", content: program ? <EligiblePatients program={program} /> : null, hidden: !program },
          { id: "errors", label: "Errors", content: program ? <CampaignErrors program={program} /> : null, hidden: !program },
          {
            id: "notifications",
            label: "Reminder Notifications",
            content: program ? <ReminderNotifications program={program} /> : null,
            hidden: !program,
          },
        ]}
      />
    </>
  );
}

function CampaignForm({ program, onSaved }: { program: Program | null; onSaved: () => void }) {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const action = useAdminAction();
  const confirm = useConfirm();
  const [name, setName] = useState(program?.name ?? "");
  const [orderType, setOrderType] = useState(program?.order_type ?? "");
  const [leadDays, setLeadDays] = useState(String(program?.lead_days ?? 14));
  const [attempts, setAttempts] = useState(String(program?.attempts ?? 3));
  const [gap, setGap] = useState(String(program?.attempt_gap_days ?? 2));
  const [items, setItems] = useState<ProgramItem[]>(program?.items ?? []);
  const [error, setError] = useState("");
  const extras = useRecordRow("resupply", "campaign_extras", { field: "program_id", value: program?.id ?? "" });
  const [details, setDetails] = useState<{ history_months: string; description: string; notify_time: string } | null>(null);
  const shown = details ?? {
    history_months: recordText(extras.row?.values.history_months),
    description: recordText(extras.row?.values.description),
    notify_time: recordText(extras.row?.values.notify_time),
  };
  const canChange = access.canWrite("resupply.settings.change");

  const save = () => {
    if (!name.trim()) return setError("Campaign Name is Required");
    const body = {
      name: name.trim(),
      items: items.filter((item) => item.code.trim()),
      order_type: orderType,
      lead_days: Number(leadDays) || 0,
      attempts: Number(attempts) || 1,
      attempt_gap_days: Number(gap) || 1,
    };
    void action.run(
      async () => {
        const saved = program ? await saveProgram(tenantId, program.id, body) : await addProgram(tenantId, body);
        if (details) {
          const values = {
            program_id: saved.id,
            history_months: shown.history_months === "" ? null : Number(shown.history_months),
            description: shown.description,
            notify_time: shown.notify_time,
          };
          await putRecord(tenantId, "resupply", "campaign_extras", program ? extras.row : undefined, { values });
        }
        return saved;
      },
      "Saved successfully.",
      { refresh: [programsKey(tenantId), recordsKey(tenantId, "resupply", "campaign_extras")], after: onSaved },
    );
  };

  return (
    <Card title="General Information">
      <FormGrid>
        <TextField label="Campaign Name" required value={name} error={error} disabled={!canChange} onChange={(event) => setName(event.target.value)} />
        <TextField
          label="Order History Search (Months)"
          type="number"
          min={0}
          max={120}
          value={shown.history_months}
          disabled={!canChange}
          onChange={(event) => setDetails({ ...shown, history_months: event.target.value })}
        />
        <TextField label="Order Type" value={orderType} disabled={!canChange} onChange={(event) => setOrderType(event.target.value)} />
        <TextField label="Days Before Due" type="number" value={leadDays} disabled={!canChange} onChange={(event) => setLeadDays(event.target.value)} />
        <TextField label="Attempts" type="number" value={attempts} disabled={!canChange} onChange={(event) => setAttempts(event.target.value)} />
        <TextField label="Days Between Attempts" type="number" value={gap} disabled={!canChange} onChange={(event) => setGap(event.target.value)} />
      </FormGrid>
      <TextArea
        label="Description"
        maxLength={2000}
        value={shown.description}
        disabled={!canChange}
        onChange={(event) => setDetails({ ...shown, description: event.target.value })}
      />
      <div className="ca-admin-section-title">Product Details</div>
      <table className="ca-admin-matrix" aria-label="Product Details">
        <thead>
          <tr>
            <th>HCPCS</th>
            <th>Description</th>
            <th>Every (Days)</th>
            <th>Quantity</th>
            <th aria-label="Remove" />
          </tr>
        </thead>
        <tbody>
          {items.map((item, index) => {
            const set = (change: Partial<ProgramItem>) => setItems(items.map((other, at) => (at === index ? { ...other, ...change } : other)));
            return (
              <tr key={index}>
                <td>
                  <input aria-label="HCPCS" value={item.code} disabled={!canChange} onChange={(event) => set({ code: event.target.value })} />
                </td>
                <td>
                  <input aria-label="Description" value={item.label ?? ""} disabled={!canChange} onChange={(event) => set({ label: event.target.value })} />
                </td>
                <td>
                  <input aria-label="Every (Days)" type="number" value={item.every_days} disabled={!canChange} onChange={(event) => set({ every_days: Number(event.target.value) || 0 })} />
                </td>
                <td>
                  <input aria-label="Quantity" type="number" value={item.quantity ?? 1} disabled={!canChange} onChange={(event) => set({ quantity: Number(event.target.value) || 1 })} />
                </td>
                <td>
                  {canChange ? (
                    <button type="button" className="ca-admin-link" onClick={() => setItems(items.filter((_, at) => at !== index))}>
                      Remove
                    </button>
                  ) : null}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <div className="ca-admin-section-title">Schedule Notification Time</div>
      <TextField
        label="Schedule Notification Time"
        type="time"
        value={shown.notify_time}
        disabled={!canChange}
        onChange={(event) => setDetails({ ...shown, notify_time: event.target.value })}
      />
      {canChange ? (
        <div className="ca-admin-actions">
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setItems([...items, { code: "", label: "", every_days: 90, quantity: 1 }])}>
            Add Product
          </button>
          {program ? (
            <button
              type="button"
              className="cc-btn cc-btn-stroked"
              disabled={action.busy}
              onClick={async () => {
                if (program.active && !(await confirm({ message: `Deactivate ${program.name}?`, danger: true }))) return;
                void action.run(
                  () => (program.active ? deactivateProgram(tenantId, program.id) : reactivateProgram(tenantId, program.id)),
                  "Saved successfully.",
                  { refresh: [programsKey(tenantId)], after: onSaved },
                );
              }}
            >
              {program.active ? "Deactivate" : "Activate"}
            </button>
          ) : null}
          <button type="button" className="cc-btn" disabled={action.busy} onClick={save}>
            Save
          </button>
        </div>
      ) : null}
    </Card>
  );
}

function EligiblePatients({ program }: { program: Program }) {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const confirm = useConfirm();
  const action = useAdminAction();
  const key = ["classic", "admin", "program-enrolments", tenantId, program.id];
  const enrolments = useQuery({ queryKey: key, queryFn: () => fetchEnrolments(tenantId, { program_id: program.id, limit: 500 }) });
  const [bulk, setBulk] = useState(false);
  const rows = enrolments.data?.rows ?? [];
  const columns: GridColumn<Enrolment>[] = [
    { id: "contact_id", header: "Patient Name", value: (row) => row.contact_id.slice(0, 8) },
    { id: "dob", header: "Dob", value: () => "" },
    { id: "campaign", header: "Campaign", value: () => program.name },
    { id: "status", header: "Subscription", value: (row) => ENROLMENT_STATUS[row.status] ?? row.status },
    { id: "next_due_on", header: "Next Due", value: (row) => formatDate(row.next_due_on) },
  ];
  const canChange = access.canWrite("resupply.change");
  const live = rows.filter((row) => row.status !== "stopped").map((row) => row.id);

  return (
    <LoadState loading={enrolments.isPending} error={enrolments.error}>
      <DataGrid
        label="Eligible Patients"
        columns={columns}
        rows={rows}
        rowKey={(row) => row.id}
        toolbar={
          canChange ? (
            <GridButtons>
              <button
                type="button"
                className="cc-btn cc-btn-warn"
                disabled={!live.length || action.busy}
                onClick={async () => {
                  if (await confirm({ message: `Unsubscribe all ${live.length} patients?`, danger: true }))
                    void action.run(() => moveMany(tenantId, live, "stopped", "Unsubscribed from the campaign"), "Saved successfully.", { refresh: [key] });
                }}
              >
                Unsubscribe All
              </button>
              <button type="button" className="cc-btn" disabled={!rows.length} onClick={() => setBulk(true)}>
                Bulk Action
              </button>
            </GridButtons>
          ) : undefined
        }
      />
      {bulk ? (
        <BulkAction
          count={rows.length}
          onClose={() => setBulk(false)}
          onApply={(to, reason) =>
            void action.run(() => moveMany(tenantId, rows.map((row) => row.id), to, reason), "Saved successfully.", {
              refresh: [key],
              after: () => setBulk(false),
            })
          }
        />
      ) : null}
    </LoadState>
  );
}

function BulkAction({
  count,
  onClose,
  onApply,
}: {
  count: number;
  onClose: () => void;
  onApply: (to: "active" | "paused" | "stopped", reason: string) => void;
}) {
  const [to, setTo] = useState<"active" | "paused" | "stopped">("paused");
  const [reason, setReason] = useState("");
  return (
    <Dialog
      title="Bulk Action"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn" onClick={() => onApply(to, reason)}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <p>{count} patients</p>
      <FormGrid>
        <SelectField
          label="Subscription"
          value={to}
          options={[
            { value: "active", label: "Subscribe" },
            { value: "paused", label: "Pause" },
            { value: "stopped", label: "Unsubscribe" },
          ]}
          onChange={(event) => setTo(event.target.value as typeof to)}
        />
        <TextField label="Reason" value={reason} onChange={(event) => setReason(event.target.value)} />
      </FormGrid>
    </Dialog>
  );
}

/** The program's cycles, for its Errors and Reminder Notifications. */
function useProgramCycles(program: Program) {
  const tenantId = useTenantId();
  return useQuery({
    queryKey: ["classic", "admin", "program-cycles", tenantId, program.id],
    queryFn: () => fetchCycles(tenantId, { limit: 500 }).then((page) => page.rows.filter((cycle) => cycle.program_id === program.id)),
  });
}

/** Cycles held for a person: why each could not go on by itself. */
function CampaignErrors({ program }: { program: Program }) {
  const cycles = useProgramCycles(program);
  const rows = (cycles.data ?? []).filter((cycle) => cycle.review_reason || cycle.status === "escalated");
  const columns: GridColumn<Cycle>[] = [
    { id: "insurance", header: "Insurance", value: (row) => (row.insurance_changed ? "Changed" : "") },
    { id: "fee", header: "FeeSchedule Type", value: () => program.order_type || "Resupply" },
    { id: "status", header: "State", value: (row) => words(row.status) },
    { id: "items", header: "HCPCS", value: (row) => row.items.map((item) => item.code).join(", ") },
    { id: "error", header: "Error", value: (row) => row.review_reason || row.outcome_reason || "No answer after the last ask" },
    { id: "due_on", header: "Due", value: (row) => formatDate(row.due_on) },
  ];
  return (
    <LoadState loading={cycles.isPending} error={cycles.error} onRetry={() => void cycles.refetch()}>
      <DataGrid label="Campaign errors" columns={columns} rows={rows} rowKey={(row) => row.id} />
    </LoadState>
  );
}

const PENDING = new Set(["scheduled", "queued", "held"]);
const SENT = new Set(["sent", "delivered"]);

/** The texts and emails the program's cycles will send (Pending) or sent (Success). */
function ReminderNotifications({ program }: { program: Program }) {
  const tenantId = useTenantId();
  const cycles = useProgramCycles(program);
  const ids = new Set((cycles.data ?? []).map((cycle) => cycle.id));
  const messages = useQuery({
    queryKey: ["classic", "admin", "program-messages", tenantId, program.id],
    queryFn: () => fetchMessages(tenantId, { record_type: "resupply_cycle", limit: 500 }),
  });
  const mine = (messages.data?.rows ?? []).filter((message) => message.record_id && ids.has(message.record_id));
  const columns: GridColumn<Message>[] = [
    { id: "order", header: "Order No", value: (row) => (row.record_id ?? "").slice(0, 8) },
    { id: "channel", header: "Method Type", value: (row) => words(row.channel) },
    { id: "template_key", header: "Template", value: (row) => words(row.template_key) },
    { id: "contact", header: "Patient Name", value: (row) => (row.contact_id ?? "").slice(0, 8) },
    { id: "date", header: "Date", value: (row) => formatDateTime(row.sent_at ?? row.not_before ?? row.created_at) },
    { id: "status", header: "Status", value: (row) => MESSAGE_STATUS[row.status] ?? words(row.status) },
    { id: "problem", header: "Remarks" },
    { id: "allowed_why", header: "Why Allowed" },
  ];
  const grid = (label: string, rows: Message[]) => <DataGrid label={label} columns={columns} rows={rows} rowKey={(row) => row.id} />;
  return (
    <LoadState loading={cycles.isPending || messages.isPending} error={cycles.error ?? messages.error}>
      <Tabs
        label="Reminder Notifications"
        items={[
          { id: "pending", label: "Pending", content: grid("Pending notifications", mine.filter((row) => PENDING.has(row.status))) },
          { id: "success", label: "Success", content: grid("Sent notifications", mine.filter((row) => SENT.has(row.status))) },
        ]}
      />
    </LoadState>
  );
}

function CampaignTemplates() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const sets = useQuery({ queryKey: setsKey(tenantId), queryFn: () => fetchQuestionSets(tenantId) });
  const [editing, setEditing] = useState<QuestionSet | "new" | null>(null);
  const columns: GridColumn<QuestionSet>[] = [
    { id: "id", header: "Id", value: (row) => row.id.slice(0, 8) },
    { id: "name", header: "Template Name" },
    { id: "status", header: "Status", value: (row) => activeLabel(row.active) },
  ];
  const canChange = access.canWrite("resupply.settings.change");
  return (
    <LoadState loading={sets.isPending} error={sets.error} onRetry={() => void sets.refetch()}>
      <DataGrid
        label="Campaign templates"
        columns={columns}
        rows={sets.data ?? []}
        rowKey={(row) => row.id}
        onRowClick={canChange ? setEditing : undefined}
        toolbar={
          canChange ? (
            <GridButtons>
              <button type="button" className="cc-btn" onClick={() => setEditing("new")}>
                Add Template
              </button>
            </GridButtons>
          ) : undefined
        }
      />
      {editing ? <TemplateDialog set={editing === "new" ? null : editing} onClose={() => setEditing(null)} /> : null}
    </LoadState>
  );
}

function TemplateDialog({ set, onClose }: { set: QuestionSet | null; onClose: () => void }) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const [name, setName] = useState(set?.name ?? "");
  const [codes, setCodes] = useState((set?.codes ?? []).join(", "));
  const [error, setError] = useState("");
  return (
    <Dialog
      title="Campaign Template"
      onClose={onClose}
      actions={
        <>
          <button
            type="button"
            className="cc-btn"
            disabled={action.busy}
            onClick={() => {
              if (!name.trim()) return setError("Template Name is Required");
              void action.run(
                () =>
                  saveQuestionSet(
                    tenantId,
                    {
                      name: name.trim(),
                      codes: codes.split(",").map((code) => code.trim()).filter(Boolean),
                      payer_id: set?.payer_id ?? "",
                      questions: set?.questions ?? [],
                    },
                    set?.id ?? "",
                  ),
                "Saved successfully.",
                { refresh: [setsKey(tenantId)], after: onClose },
              );
            }}
          >
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <FormGrid>
        <TextField label="Template Name" required value={name} error={error} onChange={(event) => setName(event.target.value)} />
        <TextField label="HCPCS" hint="Separate codes with commas" value={codes} onChange={(event) => setCodes(event.target.value)} />
      </FormGrid>
    </Dialog>
  );
}

import { useMutation, useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { CLAIM_STATUS, fetchCharges, fetchClaims, fetchOrderPrices, secondaryClaim, type Charge, type Claim } from "../../../../features/billing/api";
import type { Contact } from "../../../../features/contacts/api";
import { downloadDocument, fetchDocuments, readBase64, saveFile, setDocumentActive, sizeText, uploadDocument, type StoredDocument } from "../../../../features/documents/api";
import { sendFromRecord } from "../../../../features/contacts/recordApi";
import { fetchMessages, fetchTemplates, MESSAGE_STATUS, sendText, type Message } from "../../../../features/messaging/api";
import { fetchLibrary, keepLetter, letterPdf, saveFile as saveLetter } from "../../../../features/messaging/libraryApi";
import { fetchHistory, fetchInsurance, runChecks, type Order, type StatusMove } from "../../../../features/orders/api";
import { fetchChanges, type FieldChange } from "../../../../features/orders/deskApi";
import { messageOf } from "../../../../lib/api";
import { DataGrid, Dialog, FileUpload, FormGrid, LoadState, SelectField, TextArea, TextField, useConfirm, useClassicToast, type GridColumn } from "../../../components";
import { mdy, mdyTime, money, words } from "../shared/format";
import { useBranches, useLists, usePeople } from "../shared/lookups";
import { OrderHeaderFacts } from "./OrderHeader";
import { statusLabel, useOrderLists, useRefreshOrder } from "./data";
import { GenerateClaimDialog } from "./dialogs";

/** The order page's other tabs: Summary, Documents, Communication, Billing Validations,
 *  Claims and Order Audit. */

function Panel({ title, children, actions }: { title: string; children: React.ReactNode; actions?: React.ReactNode }) {
  return (
    <section className="po-panel" aria-label={title}>
      <div className="po-panel-head" style={{ cursor: "default" }}>
        <span>{title}</span>
        {actions ? <span style={{ marginLeft: "auto", display: "inline-flex", gap: 6 }}>{actions}</span> : null}
      </div>
      <div className="po-panel-body">{children}</div>
    </section>
  );
}

/* ---------- Summary ---------- */

export function SummaryTab({ order, patient }: { order: Order; patient: Contact | undefined }) {
  const { tenant } = useWorkspace();
  const lists = useOrderLists();
  const branches = useBranches();
  const people = usePeople();
  const insurance = useQuery({ queryKey: ["classic", "po", "order-insurance", tenant.id, order.id], retry: false, queryFn: () => fetchInsurance(tenant.id, order.id) });
  const prices = useQuery({
    queryKey: ["classic", "po", "order-prices", tenant.id, order.id, order.items.length],
    retry: false,
    queryFn: async () => {
      try {
        return await fetchOrderPrices(tenant.id, order.id);
      } catch {
        return null;
      }
    },
  });
  const quote = (itemId: string) => prices.data?.items.find((line) => line.item_id === itemId)?.quote;
  return (
    <div>
      <Panel title="Order Summary">
        <OrderHeaderFacts
          facts={[
            ["Order Number", order.number],
            ["Patient", patient ? `${patient.last_name}, ${patient.first_name}` : ""],
            ["DOB", mdy(patient?.dob)],
            ["Order Type", lists.labelOf("order_type", order.order_type)],
            ["Workflow Status", statusLabel(order.status)],
            ["Assign To", people.nameOf(order.assignee_id)],
            ["Branch", branches.nameOf(order.branch_id)],
            ["Order Date", mdy(order.order_date)],
            ["Date Needed", mdy(order.needed_date)],
            ["Ordering Doctor", order.prescriber_name],
            ["NPI", order.prescriber_npi],
            ["Self Pay", order.self_pay ? "Yes" : "No"],
            ["Order Legacy ID", order.external_id],
            ["Created On", mdyTime(order.created_at)],
          ]}
        />
      </Panel>
      <Panel title="Insurance">
        <LoadState loading={insurance.isPending} error={insurance.error}>
          {(insurance.data?.policies ?? []).length === 0 ? <p className="cc-loading">No insurance on the order.</p> : null}
          <OrderHeaderFacts facts={(insurance.data?.policies ?? []).map((policy) => [policy.rank_label, `${policy.payer_name}${policy.plan_name ? ` - ${policy.plan_name}` : ""}`])} />
        </LoadState>
      </Panel>
      <Panel title="Products">
        <DataGrid
          label="Summary products"
          columns={[
            { id: "code", header: "HCPCS" },
            { id: "quantity", header: "Qty", align: "right" },
            { id: "price_type", header: "P/R", value: (item) => lists.labelOf("price_type", item.price_type) },
            { id: "modifiers", header: "Modifiers", value: (item) => item.modifiers.join(", ") },
            { id: "charge", header: "Charge($)", align: "right", value: (item) => money(item.charge_cents ?? quote(item.id)?.charge_cents) },
            { id: "allowed", header: "Allowed($)", align: "right", value: (item) => money(quote(item.id)?.allowed_cents) },
          ]}
          rows={order.items}
          rowKey={(item) => item.id}
          defaultPageSize={25}
          emptyText="No products."
        />
      </Panel>
    </div>
  );
}

/* ---------- Documents ---------- */

function UploadDialog({ order, onClose }: { order: Order; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const lists = useLists();
  const [kind, setKind] = useState("");
  const [title, setTitle] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const upload = useMutation({
    mutationFn: async () => {
      const data = await readBase64(file!);
      return uploadDocument(tenant.id, { owner_type: "order", owner_id: order.id, kind: kind || "OTH", title: title.trim() || file!.name, content_type: file!.type || "application/pdf", data });
    },
    onSuccess: () => {
      toast.success("Document uploaded successfully.");
      refresh();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Upload Document"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn" disabled={!file || upload.isPending} onClick={() => upload.mutate()}>
            Upload
          </button>
        </>
      }
    >
      <FormGrid>
        <SelectField label="Document Type" placeholder="Select" options={lists.optionsOf("document_type")} value={kind} onChange={(event) => setKind(event.target.value)} />
        <TextField label="Document Name" value={title} onChange={(event) => setTitle(event.target.value)} />
      </FormGrid>
      <FileUpload accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff" maxMb={25} onFiles={(files) => setFile(files[0] ?? null)} />
      {file ? <p>{file.name}</p> : null}
    </Dialog>
  );
}

export function DocumentsTab({ order, canChange }: { order: Order; canChange: boolean }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const confirm = useConfirm();
  const refresh = useRefreshOrder();
  const lists = useLists();
  const people = usePeople();
  const navigate = useNavigate();
  const [uploading, setUploading] = useState(false);
  const documents = useQuery({ queryKey: ["classic", "po", "order-documents", tenant.id, order.id], retry: false, queryFn: () => fetchDocuments(tenant.id, { owner_type: "order", owner_id: order.id, limit: 200 }) });
  const remove = useMutation({
    mutationFn: (row: StoredDocument) => setDocumentActive(tenant.id, row.id, false),
    onSuccess: () => {
      toast.success("Document removed.");
      refresh();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const columns: GridColumn<StoredDocument>[] = [
    { id: "title", header: "Document Name" },
    { id: "kind", header: "Document Type", value: (row) => lists.labelOf("document_type", row.kind) },
    { id: "page_count", header: "Pages", align: "right" },
    { id: "size", header: "Size", value: (row) => sizeText(row.size_bytes) },
    { id: "received_at", header: "Received On", value: (row) => mdyTime(row.received_at) },
    { id: "created_by", header: "Uploaded By", value: (row) => people.nameOf(row.created_by) || row.source },
    {
      id: "actions",
      header: "Actions",
      sortable: false,
      filter: false,
      cell: (row) => (
        <span style={{ display: "inline-flex", gap: 4 }} onClick={(event) => event.stopPropagation()}>
          <button
            type="button"
            className="cc-icon-button"
            title="Download"
            aria-label={`Download ${row.title}`}
            onClick={async () => {
              try {
                saveFile(await downloadDocument(tenant.id, row.id));
              } catch (caught) {
                toast.error(messageOf(caught));
              }
            }}
          >
            <Download size={14} aria-hidden />
          </button>
          {canChange ? (
            <button
              type="button"
              className="cc-btn cc-btn-stroked po-small"
              onClick={async () => {
                if (await confirm({ message: `Remove ${row.title} from the order?`, danger: true })) remove.mutate(row);
              }}
            >
              Remove
            </button>
          ) : null}
        </span>
      ),
    },
  ];
  return (
    <Panel
      title="Documents"
      actions={
        canChange ? (
          <button type="button" className="cc-btn po-small" onClick={() => setUploading(true)}>
            Upload Document
          </button>
        ) : null
      }
    >
      <DataGrid
        label="Order documents"
        columns={columns}
        rows={documents.data?.rows ?? []}
        rowKey={(row) => row.id}
        loading={documents.isPending}
        error={documents.error ? messageOf(documents.error) : undefined}
        onRowClick={(row) => void navigate(`/classic/document/documentManagement/${row.id}`)}
        emptyText="No documents."
        storageKey="classic-order-documents"
      />
      {uploading ? <UploadDialog order={order} onClose={() => setUploading(false)} /> : null}
    </Panel>
  );
}

/* ---------- Communication ---------- */

function SendTextDialog({ order, onClose }: { order: Order; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const [text, setText] = useState("");
  const [template, setTemplate] = useState("");
  const templates = useQuery({
    queryKey: ["classic", "po", "text-templates", tenant.id],
    retry: false,
    queryFn: async () => {
      try {
        return (await fetchTemplates(tenant.id)).filter((one) => one.channel === "text" || one.channel === "email");
      } catch {
        return [];
      }
    },
  });
  const send = useMutation({
    mutationFn: async (channel: "text" | "email") => {
      if (channel === "text") return sendText(tenant.id, order.contact_id, text, "care");
      const sent = await sendFromRecord(tenant.id, order.contact_id, { channel: "email", body: text, purpose: "care", document_ids: [], days: 7 });
      if (sent.message.problem) throw new Error(sent.message.problem);
      return sent;
    },
    onSuccess: (_found, channel) => {
      toast.success(channel === "text" ? "Text sent successfully." : "Email sent successfully.");
      refresh();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const keyOf = (one: { owner: string; key: string; channel: string }) => `${one.owner}|${one.key}|${one.channel}`;
  return (
    <Dialog
      title="Order Communication"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn" disabled={!text.trim() || send.isPending} onClick={() => send.mutate("email")}>
            Save &amp; Email
          </button>
          <button type="button" className="cc-btn" disabled={!text.trim() || send.isPending} onClick={() => send.mutate("text")}>
            Save &amp; Submit
          </button>
        </>
      }
    >
      <FormGrid>
        <SelectField
          label="Template"
          placeholder="Select"
          options={(templates.data ?? []).map((one) => ({ value: keyOf(one), label: `${one.label} (${words(one.channel)})` }))}
          value={template}
          onChange={(event) => {
            setTemplate(event.target.value);
            const found = (templates.data ?? []).find((one) => keyOf(one) === event.target.value);
            if (found) setText(found.body);
          }}
        />
        <SelectField label="Send Text" options={[{ value: "sms", label: "Text message" }]} value="sms" disabled />
      </FormGrid>
      <TextArea label="Message" required rows={5} value={text} onChange={(event) => setText(event.target.value)} />
    </Dialog>
  );
}

/** "Print and Mail": a letter from the organization's letter templates, filled from the
 *  patient and the order, filed with the order's documents and handed over to print. */
function PrintMailDialog({ order, onClose }: { order: Order; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const [chosen, setChosen] = useState("");
  const letters = useQuery({ queryKey: ["classic", "po", "letter-templates", tenant.id], retry: false, queryFn: () => fetchLibrary(tenant.id, "letter") });
  const active = (letters.data?.templates ?? []).filter((one) => one.active);
  const make = useMutation({
    mutationFn: async () => {
      await keepLetter(tenant.id, chosen, order.contact_id, order.id);
      saveLetter(await letterPdf(tenant.id, chosen, order.contact_id, order.id));
    },
    onSuccess: () => {
      toast.success("Letter filed with the documents. Print it and mail it.");
      refresh();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Print and Mail"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn" disabled={!chosen || make.isPending} onClick={() => make.mutate()}>
            Print
          </button>
        </>
      }
    >
      <LoadState loading={letters.isPending} error={letters.error}>
        {active.length === 0 ? (
          <p className="cc-loading">No letter templates are set up. An owner adds them in the template library.</p>
        ) : (
          <SelectField label="Letter" required placeholder="Select" options={active.map((one) => ({ value: one.id, label: one.name }))} value={chosen} onChange={(event) => setChosen(event.target.value)} />
        )}
      </LoadState>
    </Dialog>
  );
}

export function CommunicationsTab({ order, canChange }: { order: Order; canChange: boolean }) {
  const { tenant } = useWorkspace();
  const people = usePeople();
  const [sending, setSending] = useState(false);
  const [mailing, setMailing] = useState(false);
  const messages = useQuery({
    queryKey: ["classic", "po", "order-messages", tenant.id, order.id],
    retry: false,
    queryFn: async () => {
      const [onOrder, toPatient] = await Promise.all([
        fetchMessages(tenant.id, { record_type: "order", record_id: order.id, limit: 200 }),
        fetchMessages(tenant.id, { contact_id: order.contact_id, limit: 200 }),
      ]);
      const seen = new Set<string>();
      return [...onOrder.rows, ...toPatient.rows.filter((row) => !row.record_id || row.record_id === order.id)].filter((row) => (seen.has(row.id) ? false : (seen.add(row.id), true)));
    },
  });
  const columns: GridColumn<Message>[] = [
    { id: "created_at", header: "Date", value: (row) => mdyTime(row.sent_at ?? row.created_at) },
    { id: "direction", header: "Direction", value: (row) => words(row.direction) },
    { id: "channel", header: "Type", value: (row) => words(row.channel) },
    { id: "address", header: "To / From" },
    { id: "body", header: "Message" },
    { id: "status", header: "Status", value: (row) => MESSAGE_STATUS[row.status] ?? row.status },
    { id: "sent_by", header: "Sent By", value: (row) => people.nameOf(row.sent_by) || row.employee || row.module },
  ];
  return (
    <Panel
      title="Communications"
      actions={
        canChange ? (
          <>
            <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => setMailing(true)}>
              Print and Mail
            </button>
            <button type="button" className="cc-btn po-small" onClick={() => setSending(true)}>
              Send Text
            </button>
          </>
        ) : null
      }
    >
      <DataGrid
        label="Order communications"
        columns={columns}
        rows={messages.data ?? []}
        rowKey={(row) => row.id}
        loading={messages.isPending}
        error={messages.error ? messageOf(messages.error) : undefined}
        emptyText="No communications."
      />
      {sending ? <SendTextDialog order={order} onClose={() => setSending(false)} /> : null}
      {mailing ? <PrintMailDialog order={order} onClose={() => setMailing(false)} /> : null}
    </Panel>
  );
}

/* ---------- Billing Validations ---------- */

export function ValidationsTab({ order }: { order: Order }) {
  const { tenant } = useWorkspace();
  const [status, setStatus] = useState("done");
  const checks = useQuery({ queryKey: ["classic", "po", "order-checks", tenant.id, order.id, status], retry: false, queryFn: () => runChecks(tenant.id, order.id, status) });
  const rows = checks.data?.results ?? [];
  return (
    <Panel
      title="Billing Validations"
      actions={
        <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => void checks.refetch()}>
          Run Again
        </button>
      }
    >
      <SelectField
        label="Check for a move to"
        options={[
          { value: "done", label: "Completed" },
          { value: "on_hold", label: "On hold" },
          { value: "open", label: "Open" },
        ]}
        value={status}
        onChange={(event) => setStatus(event.target.value)}
      />
      {checks.data?.blocked ? (
        <div className="cc-alert" data-tone="error">
          An error check blocks this move.
        </div>
      ) : null}
      <DataGrid
        label="Validations"
        columns={[
          { id: "label", header: "Validation" },
          { id: "severity", header: "Severity", value: (row) => words(row.severity) },
          { id: "state", header: "Result", value: (row) => words(row.state) },
          { id: "detail", header: "Detail" },
        ]}
        rows={rows}
        rowKey={(row) => row.key}
        loading={checks.isPending}
        error={checks.error ? messageOf(checks.error) : undefined}
        emptyText="No validations apply."
      />
    </Panel>
  );
}

/* ---------- Claims ---------- */

export function ClaimsTab({ order, canChange }: { order: Order; canChange: boolean }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const navigate = useNavigate();
  const [generating, setGenerating] = useState(false);
  const claims = useQuery({ queryKey: ["classic", "po", "order-claims", tenant.id, order.id], retry: false, queryFn: () => fetchClaims(tenant.id, { order_id: order.id, limit: 100 }) });
  const charges = useQuery({ queryKey: ["classic", "po", "order-charges", tenant.id, order.id], retry: false, queryFn: () => fetchCharges(tenant.id, { order_id: order.id, limit: 200 }) });
  const secondary = useMutation({
    mutationFn: (claim: Claim) => secondaryClaim(tenant.id, claim.id),
    onSuccess: () => {
      toast.success("Secondary claim created.");
      refresh();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const columns: GridColumn<Claim>[] = [
    { id: "number", header: "Claim #" },
    { id: "level", header: "Level", value: (row) => words(row.level) },
    { id: "status", header: "Status", value: (row) => CLAIM_STATUS[row.status] ?? row.status },
    { id: "total_cents", header: "Total", align: "right", value: (row) => money(row.total_cents) },
    { id: "payer_claim_number", header: "Payer Claim #" },
    { id: "submitted_at", header: "Submitted On", value: (row) => mdy(row.submitted_at) },
    { id: "created_at", header: "Created On", value: (row) => mdy(row.created_at) },
    {
      id: "secondary",
      header: "Secondary or Tertiary Claim",
      sortable: false,
      filter: false,
      cell: (row) =>
        canChange && row.level === "primary" ? (
          <button
            type="button"
            className="cc-btn cc-btn-stroked po-small"
            title="Submit Secondary or Tertiary Claim"
            onClick={(event) => {
              event.stopPropagation();
              secondary.mutate(row);
            }}
          >
            Secondary
          </button>
        ) : null,
    },
  ];
  const chargeColumns: GridColumn<Charge>[] = [
    { id: "code", header: "HCPCS" },
    { id: "units", header: "Units", align: "right" },
    { id: "service_from", header: "From", value: (row) => mdy(row.service_from) },
    { id: "service_to", header: "To", value: (row) => mdy(row.service_to) },
    { id: "amount_cents", header: "Charge", align: "right", value: (row) => money(row.amount_cents) },
    { id: "allowed_cents", header: "Allowed", align: "right", value: (row) => money(row.allowed_cents) },
    { id: "party", header: "Bill To", value: (row) => words(row.party) },
    { id: "status", header: "Status", value: (row) => words(row.status) },
  ];
  return (
    <div>
      <Panel
        title="Claims"
        actions={
          canChange && order.status === "done" ? (
            <button type="button" className="cc-btn po-small" onClick={() => setGenerating(true)}>
              Generate Claim
            </button>
          ) : null
        }
      >
        <DataGrid
          label="Order claims"
          columns={columns}
          rows={claims.data?.rows ?? []}
          rowKey={(row) => row.id}
          loading={claims.isPending}
          error={claims.error ? messageOf(claims.error) : undefined}
          onRowClick={(row) => void navigate(`/classic/billing/billingDashboard/claims/${row.id}`)}
          emptyText="No claims for this order."
        />
      </Panel>
      <Panel title="Charges">
        <DataGrid
          label="Order charges"
          columns={chargeColumns}
          rows={charges.data?.rows ?? []}
          rowKey={(row) => row.id}
          loading={charges.isPending}
          error={charges.error ? messageOf(charges.error) : undefined}
          emptyText="No charges."
        />
      </Panel>
      {generating ? <GenerateClaimDialog order={order} onClose={() => setGenerating(false)} /> : null}
    </div>
  );
}

/* ---------- Order Audit ---------- */

interface AuditRow {
  key: string;
  at: string;
  field: string;
  before: string;
  after: string;
  reason: string;
  by: string;
}

/** A person's or a record's id in a change line, named when the lookup knows it. */
const PERSON_FIELDS = new Set(["assignee_id", "owner_id", "updated_by"]);

export function AuditTab({ order }: { order: Order }) {
  const { tenant } = useWorkspace();
  const people = usePeople();
  const branches = useBranches();
  const history = useQuery({ queryKey: ["classic", "po", "order-history", tenant.id, order.id], retry: false, queryFn: () => fetchHistory(tenant.id, order.id) });
  const changes = useQuery({
    queryKey: ["classic", "po", "order-changes", tenant.id, order.id],
    retry: false,
    queryFn: async () => {
      try {
        return (await fetchChanges(tenant.id, order.id)).changes;
      } catch {
        return [] as FieldChange[];
      }
    },
  });
  const valueOf = (field: string, value: string) => {
    if (field === "status") return value ? statusLabel(value) : "";
    if (PERSON_FIELDS.has(field)) return people.nameOf(value) || value;
    if (field === "branch_id") return branches.nameOf(value) || value;
    return value;
  };
  const rows: AuditRow[] = [
    ...(history.data ?? []).map((row: StatusMove) => ({
      key: `move-${row.at}-${row.to_status}`,
      at: row.at,
      field: "Workflow Status",
      before: row.from_status ? statusLabel(row.from_status) : "",
      after: statusLabel(row.to_status),
      reason: row.reason ?? "",
      by: people.nameOf(row.by_user) || words(row.by_module),
    })),
    ...(changes.data ?? [])
      .filter((row) => row.field !== "status")
      .map((row) => ({
        key: `change-${row.id}`,
        at: row.at,
        field: row.label,
        before: valueOf(row.field, row.before),
        after: valueOf(row.field, row.after),
        reason: "",
        by: people.nameOf(row.by_user) || words(row.by_module),
      })),
  ].sort((a, b) => b.at.localeCompare(a.at));
  const columns: GridColumn<AuditRow>[] = [
    { id: "at", header: "Date/Time", value: (row) => mdyTime(row.at) },
    { id: "field", header: "Field Name" },
    { id: "before", header: "Old Value" },
    { id: "after", header: "New Value" },
    { id: "reason", header: "Reason" },
    { id: "by", header: "Changed By" },
  ];
  return (
    <Panel title="Order Audit">
      <DataGrid
        label="Order audit"
        columns={columns}
        rows={rows}
        rowKey={(row) => row.key}
        loading={history.isPending || changes.isPending}
        error={history.error ? messageOf(history.error) : undefined}
        emptyText="No changes recorded."
        storageKey="classic-order-audit"
      />
    </Panel>
  );
}


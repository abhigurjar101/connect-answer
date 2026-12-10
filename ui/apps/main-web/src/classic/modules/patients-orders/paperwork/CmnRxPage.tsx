import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { PenLine, Plus, Printer } from "lucide-react";
import { useMemo, useState } from "react";
import { useNavigate } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { addPaper, assignOrder, fetchInsurance, type Order } from "../../../../features/orders/api";
import { addRxDraft, fetchRxDrafts, openPrescribing, printRxDraft, RX_STATUS, type RxDraft } from "../../../../features/orders/orderTypesApi";
import { messageOf } from "../../../../lib/api";
import {
  DataGrid,
  FormGrid,
  SelectField,
  TextArea,
  TextField,
  useClassicAccess,
  useClassicHeader,
  useClassicToast,
  type GridColumn,
} from "../../../components";
import { daysOutstanding, DaysCell, orderPath, useOrders } from "../buckets/orderGrid";
import { lastFirst, mdy, phone, words } from "../shared/format";
import { useBranches, useContacts, useLists, usePeople } from "../shared/lookups";
import { PAPER_KIND, PURPOSE } from "./PaperHistory";
import "../buckets/buckets.css";

/**
 * The old "e-Prescription (CMN/Rx)" screens: "Draft e-Prescription (CMN/Rx)", the
 * prescription drafts of the open orders not yet prescribed or cancelled, and the Add
 * e-Prescription form (patient, insurance, assignment, physician and DME, equipment and
 * services, diagnosis, length of need, settings, note, e-signature). Saving adds the paper
 * to the chosen order and the draft the doctor signs: printed for a wet signature, or sent
 * to the e-prescribing service, whose own answer shows when it is not set up.
 */

const ESIGN = [
  { value: "", label: "Later" },
  { value: "print", label: "Print for the doctor to sign" },
  { value: "eprescribe", label: "Send to e-prescribing" },
];

interface Row {
  draft: RxDraft;
  order: Order;
}

/** The draft's e-signature step: printed for signing, or opened at the e-prescribing service. */
async function signStep(tenantId: string, draftId: string, how: string): Promise<string> {
  if (how === "print") {
    await printRxDraft(tenantId, draftId);
    return "printed";
  }
  if (how === "eprescribe") {
    const screen = await openPrescribing(tenantId, draftId);
    window.open(screen.url, "_blank", "noopener");
    return "sent";
  }
  return "";
}

function AddPrescription({ orders, onDone, onCancel }: { orders: Order[]; onDone: () => void; onCancel: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const lists = useLists();
  const people = usePeople();
  const contacts = useContacts(orders.map((order) => order.contact_id));
  const branches = useBranches();
  const [orderId, setOrderId] = useState("");
  const [kind, setKind] = useState("RX");
  const [purpose, setPurpose] = useState("initial");
  const [itemId, setItemId] = useState("");
  const [assignee, setAssignee] = useState<string | null>(null);
  const [need, setNeed] = useState("");
  const [icd, setIcd] = useState("");
  const [settings, setSettings] = useState("");
  const [note, setNote] = useState("");
  const [esign, setEsign] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const order = orders.find((entry) => entry.id === orderId);
  const contact = order ? contacts.get(order.contact_id) : undefined;
  const branch = branches.list.find((entry) => entry.id === order?.branch_id);
  const kinds = lists.optionsOf("paperwork_kind");
  const insurance = useQuery({
    queryKey: ["classic", "po", "order-insurance", tenant.id, orderId],
    enabled: Boolean(orderId),
    retry: false,
    queryFn: () => fetchInsurance(tenant.id, orderId),
  });
  const payers = insurance.data ? (insurance.data.self_pay ? "Self pay" : insurance.data.policies.map((policy) => `${policy.rank_label}: ${policy.payer_name}`).join(", ")) : "";
  const assignedTo = assignee ?? order?.assignee_id ?? "";
  const save = useMutation({
    mutationFn: async () => {
      const chosen = order!;
      await addPaper(tenant.id, chosen.id, kind, itemId || null, purpose);
      if (assignee !== null && assignee !== (chosen.assignee_id ?? "")) await assignOrder(tenant.id, chosen.id, assignee || null);
      const items = chosen.items.filter((item) => !itemId || item.id === itemId);
      const lines = items.length
        ? items.map((item) => ({ item: item.code, directions: "", quantity: String(item.quantity), refills: 0 }))
        : [{ item: lists.labelOf("paperwork_kind", kind) || PAPER_KIND[kind] || kind, directions: "", quantity: "", refills: 0 }];
      const draft = await addRxDraft(
        tenant.id,
        chosen.contact_id,
        chosen.id,
        {
          lines,
          diagnoses: icd
            .split(/[\s,;]+/)
            .map((code) => code.trim().toUpperCase())
            .filter(Boolean),
          settings: settings.trim(),
          length_of_need_months: need ? Number(need) : null,
          notes: note.trim(),
        },
        chosen.prescriber_name,
        chosen.prescriber_npi,
      );
      try {
        return await signStep(tenant.id, draft.id, esign);
      } catch (caught) {
        toast.error(messageOf(caught));
        return "";
      }
    },
    onSuccess: () => {
      toast.success("e-Prescription saved successfully.");
      onDone();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const submit = () => {
    const found: Record<string, string> = {};
    if (!orderId) found.order = "Draft Order is required.";
    if (!kind) found.kind = "Type is required.";
    if (need && !(/^\d+$/.test(need) && Number(need) >= 1 && Number(need) <= 99)) found.need = "Length of Need is 1 to 99 months (99 for life).";
    setErrors(found);
    if (Object.keys(found).length === 0) save.mutate();
  };
  return (
    <div className="cc-card po-grid-card" aria-label="Add e-Prescription">
      <h3 className="po-section-title">Patient Information</h3>
      <FormGrid>
        <SelectField
          label="Draft Orders"
          required
          placeholder="Select"
          error={errors.order}
          options={orders.map((entry) => ({ value: entry.id, label: `${entry.number} - ${lastFirst(contacts.get(entry.contact_id)) || "Patient"}` }))}
          value={orderId}
          onChange={(event) => {
            setOrderId(event.target.value);
            setAssignee(null);
          }}
        />
        <TextField label="First Name" readOnly value={contact?.first_name ?? ""} />
        <TextField label="MI" readOnly value={(contact?.middle_name ?? "").slice(0, 1)} />
        <TextField label="Last Name" readOnly value={contact?.last_name ?? ""} />
        <TextField label="Gender" readOnly value={words(contact?.gender)} />
        <TextField label="Home Phone" readOnly value={phone(contact?.phone)} />
        <TextField label="Mobile" readOnly value={phone(contact?.mobile)} />
        <TextField label="Email" readOnly value={contact?.email ?? ""} />
        <TextField label="Order Type" readOnly value={words(order?.order_type)} />
        <TextField label="Branch Office" readOnly value={branches.nameOf(order?.branch_id)} />
        <TextField label="Delivery Address" readOnly value={contact ? [contact.address, contact.city, contact.state, contact.zip].filter(Boolean).join(", ") : ""} />
        <TextField label="Insurance" readOnly value={payers} />
        <SelectField label="Assign To" placeholder="Select" disabled={!order} options={people.options} value={assignedTo} onChange={(event) => setAssignee(event.target.value)} />
      </FormGrid>
      <h3 className="po-section-title">Physician Information</h3>
      <FormGrid>
        <TextField label="Ordering Doctor" readOnly value={order?.prescriber_name ?? ""} />
        <TextField label="NPI" readOnly value={order?.prescriber_npi ?? ""} />
        <TextField label="DME" readOnly value={branch ? [branch.name, branch.npi ? `NPI ${branch.npi}` : ""].filter(Boolean).join(" · ") : tenant.name} />
      </FormGrid>
      <h3 className="po-section-title">Equipment/Services Prescribed</h3>
      <FormGrid>
        <SelectField
          label="Type"
          required
          error={errors.kind}
          options={kinds.length ? kinds : Object.entries(PAPER_KIND).map(([value, label]) => ({ value, label }))}
          value={kind}
          onChange={(event) => setKind(event.target.value)}
        />
        <SelectField label="Purpose" options={Object.entries(PURPOSE).map(([value, label]) => ({ value, label }))} value={purpose} onChange={(event) => setPurpose(event.target.value)} />
        <SelectField
          label="Product"
          placeholder="Whole order"
          options={(order?.items ?? []).map((item) => ({ value: item.id, label: `${item.code} x ${item.quantity}` }))}
          value={itemId}
          onChange={(event) => setItemId(event.target.value)}
        />
        <TextField label="Length of Need" hint="Months, 99 for life" inputMode="numeric" error={errors.need} value={need} onChange={(event) => setNeed(event.target.value)} />
        <TextField label="Diagnosis ICD-10 codes" hint="Separated by commas" value={icd} onChange={(event) => setIcd(event.target.value)} />
      </FormGrid>
      <h3 className="po-section-title">Sleep Therapy Equipment &amp; Settings</h3>
      <FormGrid>
        <TextField label="Equipment Settings" maxLength={500} value={settings} onChange={(event) => setSettings(event.target.value)} />
        <TextArea label="Note" maxLength={1000} value={note} onChange={(event) => setNote(event.target.value)} />
        <SelectField label="E-Signature" options={ESIGN} value={esign} onChange={(event) => setEsign(event.target.value)} />
      </FormGrid>
      <div className="po-actions">
        <button type="button" className="cc-btn cc-btn-stroked" onClick={onCancel}>
          Cancel
        </button>
        <button type="button" className="cc-btn" disabled={save.isPending} onClick={submit}>
          Save
        </button>
      </div>
    </div>
  );
}

/** The open orders' prescription drafts still waiting on the doctor. */
function useDrafts(orders: Order[]) {
  const { tenant } = useWorkspace();
  const results = useQueries({
    queries: orders.map((order) => ({
      queryKey: ["classic", "po", "rx-drafts", tenant.id, order.id],
      retry: false,
      staleTime: 60_000,
      queryFn: async () => {
        try {
          return await fetchRxDrafts(tenant.id, order.id);
        } catch {
          return [] as RxDraft[];
        }
      },
    })),
  });
  const rows: Row[] = [];
  orders.forEach((order, index) => {
    for (const draft of results[index]?.data ?? []) if (draft.status === "draft") rows.push({ draft, order });
  });
  return { rows, loading: results.some((result) => result.isPending) };
}

export function CmnRxPage() {
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const client = useQueryClient();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const branches = useBranches();
  const [adding, setAdding] = useState(false);
  const open = useOrders("open", { status: "open" });
  const orders = useMemo(() => (open.data?.rows ?? []).slice(0, 200), [open.data]);
  const drafts = useDrafts(orders);
  const contacts = useContacts(orders.map((order) => order.contact_id));
  const canAdd = access.canWrite("orders.change");
  const refresh = () => void client.invalidateQueries({ queryKey: ["classic", "po", "rx-drafts"] });
  const sign = useMutation({
    mutationFn: ({ id, how }: { id: string; how: string }) => signStep(tenant.id, id, how),
    onSuccess: (done) => {
      toast.success(done === "printed" ? "Prescription printed for signing." : "Prescription sent to e-prescribing.");
      refresh();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const header = useMemo(() => ({ title: adding ? "Add e-Prescription (CMN/Rx)" : "Draft e-Prescription (CMN/Rx)" }), [adding]);
  useClassicHeader(header);
  const columns: GridColumn<Row>[] = [
    { id: "draftId", header: "Draft Id", value: (row) => row.draft.id.slice(0, 8).toUpperCase() },
    { id: "patientNm", header: "Patient Name", value: (row) => lastFirst(contacts.get(row.order.contact_id)) },
    { id: "kind", header: "Rx/CMN", value: (row) => row.draft.body.lines.map((line) => line.item).join(", ") },
    { id: "orderType", header: "Order Type", value: (row) => words(row.order.order_type) },
    { id: "branch", header: "Patient Branch", value: (row) => branches.nameOf(row.order.branch_id) },
    { id: "dob", header: "Dob", value: (row) => mdy(contacts.get(row.order.contact_id)?.dob) },
    { id: "gender", header: "Gender", value: (row) => words(contacts.get(row.order.contact_id)?.gender) },
    { id: "phone", header: "Phone#", value: (row) => phone(contacts.get(row.order.contact_id)?.phone) },
    { id: "email", header: "Email", value: (row) => contacts.get(row.order.contact_id)?.email ?? "" },
    { id: "status", header: "Status", value: (row) => (row.draft.handed_at ? "Sent for e-signature" : row.draft.document_id ? "Printed" : (RX_STATUS[row.draft.status] ?? row.draft.status)) },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) =>
        canAdd ? (
          <span className="po-row-actions" onClick={(event) => event.stopPropagation()}>
            <button type="button" className="cc-icon-button" title="Print" aria-label={`Print draft ${row.draft.id}`} onClick={() => sign.mutate({ id: row.draft.id, how: "print" })}>
              <Printer size={16} aria-hidden />
            </button>
            <button
              type="button"
              className="cc-icon-button"
              title="Send for e-signature"
              aria-label={`Send draft ${row.draft.id} for e-signature`}
              onClick={() => sign.mutate({ id: row.draft.id, how: "eprescribe" })}
            >
              <PenLine size={16} aria-hidden />
            </button>
          </span>
        ) : null,
    },
    {
      id: "daysOutstanding",
      header: "Days Outstanding",
      align: "right",
      value: (row) => daysOutstanding(row.order),
      cell: (row) => <DaysCell days={daysOutstanding(row.order)} />,
    },
  ];
  if (adding) {
    return (
      <AddPrescription
        orders={orders}
        onCancel={() => setAdding(false)}
        onDone={() => {
          setAdding(false);
          refresh();
          void client.invalidateQueries({ queryKey: ["classic", "po", "papers"] });
        }}
      />
    );
  }
  return (
    <div className="cc-card po-grid-card">
      <DataGrid
        label="Draft e-Prescription (CMN/Rx)"
        columns={columns}
        rows={drafts.rows}
        rowKey={(row) => row.draft.id}
        loading={open.isPending || drafts.loading}
        error={open.error ? messageOf(open.error) : undefined}
        onRowClick={(row) => void navigate(orderPath(row.order.id))}
        storageKey="classic.po.cmnRx"
        toolbar={
          canAdd ? (
            <button type="button" className="cc-btn po-small" onClick={() => setAdding(true)}>
              <Plus size={14} aria-hidden /> Add e-Prescription
            </button>
          ) : undefined
        }
      />
    </div>
  );
}

import { useMutation, useQuery } from "@tanstack/react-query";
import { Trash2 } from "lucide-react";
import { useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchContacts } from "../../../../features/contacts/api";
import { addOrder, assignOrder, type ItemInput, type NewOrder } from "../../../../features/orders/api";
import { saveDetails, setOwner, setWarehouse } from "../../../../features/orders/deskApi";
import { messageOf } from "../../../../lib/api";
import { Checkbox, DateField, FormGrid, SelectField, TextArea, TextField, useClassicAccess, useClassicHeader, useClassicToast } from "../../../components";
import "../shared/po.css";
import { lastFirst, mdy, todayIso } from "../shared/format";
import { useBranches, usePeople } from "../shared/lookups";
import { ORDER_PATH, PATIENT_PATH, usePatient, useOrderLists, useWarehouses, YES_NO } from "./data";
import "./orders.css";

/**
 * The old "Add New Order" (order-quick-add): the patient, then Order Information (Order
 * Type, Workflow Status, Order Owner, Assign To, Warehouse, Branch, Delivered By,
 * Technician, STAT), Instructions, and the products. Saving opens the new order. The
 * patient comes from `?contactId=` (the patient page's "Add Order"), or is searched here.
 * The owner and warehouse are set on the new order, and Delivered By, Technician, STAT and
 * the instructions are saved as its order details, right after it is made.
 */

const ADD_DETAILS = ["delivered_by_id", "technician_id", "stat", "scheduling_instructions", "voucher_instructions"] as const;
type AddDetail = (typeof ADD_DETAILS)[number];

const noLine: ItemInput = { code: "", quantity: 1, charge_cents: null, authorization_required: null, price_type: "", modifiers: [] };

function PatientPicker({ onPick }: { onPick: (id: string) => void }) {
  const { tenant } = useWorkspace();
  const [q, setQ] = useState("");
  const found = useQuery({
    queryKey: ["classic", "po", "order-add-patients", tenant.id, q],
    enabled: q.trim().length >= 2,
    retry: false,
    queryFn: () => fetchContacts(tenant.id, { q: q.trim(), limit: 10 }),
  });
  return (
    <div>
      <TextField label="Patient" required placeholder="Search by name, phone or DOB" value={q} onChange={(event) => setQ(event.target.value)} />
      {(found.data?.rows ?? []).length ? (
        <ul className="cc-menu" role="listbox" aria-label="Patients found" style={{ position: "static", listStyle: "none", margin: 0, padding: 0 }}>
          {found.data!.rows.map((row) => (
            <li key={row.id}>
              <button type="button" className="cc-menu-item" onClick={() => onPick(row.id)}>
                {lastFirst(row)} {row.dob ? `(${mdy(row.dob)})` : ""}
              </button>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

export function OrderAddPage() {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const navigate = useNavigate();
  const access = useClassicAccess();
  const lists = useOrderLists();
  const branches = useBranches();
  const people = usePeople();
  const [params] = useSearchParams();
  const [contactId, setContactId] = useState(params.get("contactId") ?? "");
  const patient = usePatient(contactId);
  const [form, setForm] = useState<Omit<NewOrder, "contact_id">>({ order_type: "", branch_id: null, order_date: todayIso(), needed_date: "", self_pay: false, prescriber_name: "", prescriber_npi: "", external_id: "" });
  const [assignee, setAssignee] = useState("");
  const [owner, setOwnerId] = useState("");
  const [warehouse, setWarehouseId] = useState("");
  const warehouses = useWarehouses();
  const [extra, setExtra] = useState<Record<AddDetail, string>>({ delivered_by_id: "", technician_id: "", stat: "", scheduling_instructions: "", voucher_instructions: "" });
  const setDetail = (key: AddDetail, value: string) => setExtra((current) => ({ ...current, [key]: value }));
  const [lines, setLines] = useState<ItemInput[]>([{ ...noLine }]);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const header = useMemo(() => ({ title: "Add New Order" }), []);
  useClassicHeader(header);
  const set = (change: Partial<NewOrder>) => setForm((current) => ({ ...current, ...change }));
  const setLine = (index: number, change: Partial<ItemInput>) => setLines(lines.map((line, at) => (at === index ? { ...line, ...change } : line)));

  const save = useMutation({
    mutationFn: async () => {
      const made = await addOrder(tenant.id, {
        ...form,
        contact_id: contactId,
        items: lines.filter((line) => line.code.trim()).map((line) => ({ ...line, code: line.code.trim().toUpperCase() })),
      });
      if (assignee) await assignOrder(tenant.id, made.id, assignee);
      if (owner) await setOwner(tenant.id, made.id, owner);
      if (warehouse) await setWarehouse(tenant.id, made.id, warehouse);
      const values = Object.fromEntries(ADD_DETAILS.map((key) => [key, extra[key].trim()]).filter(([, value]) => value));
      if (Object.keys(values).length > 0) await saveDetails(tenant.id, made.id, values);
      return made;
    },
    onSuccess: (made) => {
      toast.success("Order saved successfully.");
      void navigate(`${ORDER_PATH}/${made.id}?tab=orderInfo`);
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const submit = () => {
    const found: Record<string, string> = {};
    if (!contactId) found.patient = "Patient is required.";
    if (!form.order_type) found.order_type = "Order Type is required.";
    if (!owner && people.options.length > 0) found.owner = "Order Owner is required.";
    if (!form.branch_id && branches.options.length > 0) found.branch_id = "Branch is required.";
    if (form.prescriber_npi && !/^\d{10}$/.test(form.prescriber_npi)) found.npi = "NPI must be 10 digits.";
    setErrors(found);
    if (Object.keys(found).length === 0) save.mutate();
  };
  const canChange = access.canWrite("orders.change");

  return (
    <div>
      <section className="po-panel" aria-label="Patient">
        <div className="po-panel-head" style={{ cursor: "default" }}>
          Patient
        </div>
        <div className="po-panel-body">
          {contactId && patient.data ? (
            <p>
              <strong>{lastFirst(patient.data)}</strong> {patient.data.dob ? `DOB: ${mdy(patient.data.dob)}` : ""}{" "}
              <button type="button" className="po-link" onClick={() => setContactId("")}>
                Change
              </button>
            </p>
          ) : (
            <PatientPicker onPick={setContactId} />
          )}
          {errors.patient ? <span className="cc-field-error">{errors.patient}</span> : null}
        </div>
      </section>
      <section className="po-panel" aria-label="Order Information">
        <div className="po-panel-head" style={{ cursor: "default" }}>
          Order Information
        </div>
        <div className="po-panel-body">
          <FormGrid>
            <SelectField label="Order Type" required placeholder="Select" options={lists.optionsOf("order_type")} value={form.order_type ?? ""} error={errors.order_type} onChange={(event) => set({ order_type: event.target.value })} />
            <SelectField label="Workflow Status" required options={[{ value: "open", label: "Open" }]} value="open" disabled />
            <SelectField label="Order Owner" required placeholder="Select" options={people.options} value={owner} error={errors.owner} onChange={(event) => setOwnerId(event.target.value)} />
            <SelectField label="Assign To" required placeholder="Select" options={people.options} value={assignee} onChange={(event) => setAssignee(event.target.value)} />
            <SelectField label="Warehouse" placeholder="Select" options={warehouses.options} value={warehouse} onChange={(event) => setWarehouseId(event.target.value)} />
            <SelectField label="Branch" required placeholder="Select" options={branches.options} value={form.branch_id ?? ""} error={errors.branch_id} onChange={(event) => set({ branch_id: event.target.value || null })} />
            <DateField label="Order Date" value={form.order_date ?? ""} onChange={(event) => set({ order_date: event.target.value })} />
            <DateField label="Date Needed" value={form.needed_date ?? ""} onChange={(event) => set({ needed_date: event.target.value })} />
            <TextField label="Ordering Doctor" value={form.prescriber_name ?? ""} onChange={(event) => set({ prescriber_name: event.target.value })} />
            <TextField label="NPI" inputMode="numeric" maxLength={10} value={form.prescriber_npi ?? ""} error={errors.npi} onChange={(event) => set({ prescriber_npi: event.target.value.replace(/\D/g, "") })} />
            <TextField label="Order Legacy ID" maxLength={75} value={form.external_id ?? ""} onChange={(event) => set({ external_id: event.target.value })} />
            <SelectField label="Delivered By" placeholder="Select" options={people.options} value={extra.delivered_by_id} onChange={(event) => setDetail("delivered_by_id", event.target.value)} />
            <SelectField label="Technician" placeholder="Select" options={people.options} value={extra.technician_id} onChange={(event) => setDetail("technician_id", event.target.value)} />
            <SelectField label="STAT" placeholder="Select" options={YES_NO} value={extra.stat} onChange={(event) => setDetail("stat", event.target.value)} />
            <Checkbox label="Self Pay" checked={Boolean(form.self_pay)} onChange={(event) => set({ self_pay: event.target.checked })} />
          </FormGrid>
        </div>
      </section>
      <section className="po-panel" aria-label="Instructions">
        <div className="po-panel-head" style={{ cursor: "default" }}>
          Instructions
        </div>
        <div className="po-panel-body">
          <FormGrid>
            <TextArea label="Order / Scheduling Instructions" rows={2} maxLength={2000} value={extra.scheduling_instructions} onChange={(event) => setDetail("scheduling_instructions", event.target.value)} />
            <TextArea label="Voucher / Delivery Ticket Instructions" rows={2} maxLength={2000} value={extra.voucher_instructions} onChange={(event) => setDetail("voucher_instructions", event.target.value)} />

          </FormGrid>
        </div>
      </section>
      <section className="po-panel" aria-label="Products">
        <div className="po-panel-head" style={{ cursor: "default" }}>
          <span>Products</span>
          <button type="button" className="cc-btn po-small" style={{ marginLeft: "auto" }} onClick={() => setLines([...lines, { ...noLine }])}>
            Add Product
          </button>
        </div>
        <div className="po-panel-body">
          {lines.map((line, index) => (
            <div key={index} style={{ display: "flex", alignItems: "flex-end", gap: 8 }}>
              <FormGrid>
                <TextField label="HCPCS" value={line.code} onChange={(event) => setLine(index, { code: event.target.value })} />
                <TextField label="Qty" type="number" min={1} value={String(line.quantity ?? 1)} onChange={(event) => setLine(index, { quantity: Number(event.target.value) })} />
                <SelectField label="P/R" placeholder="Select" options={lists.optionsOf("price_type")} value={line.price_type ?? ""} onChange={(event) => setLine(index, { price_type: event.target.value })} />
                <TextField label="Modifiers" hint="e.g. NU, RR" value={(line.modifiers ?? []).join(", ")} onChange={(event) => setLine(index, { modifiers: event.target.value.split(/[\s,]+/).map((mod) => mod.toUpperCase()).filter(Boolean).slice(0, 4) })} />
              </FormGrid>
              <button type="button" className="cc-icon-button" aria-label={`Remove product ${index + 1}`} title="Delete" onClick={() => setLines(lines.filter((_, at) => at !== index))}>
                <Trash2 size={14} aria-hidden />
              </button>
            </div>
          ))}
        </div>
      </section>
      <div className="po-order-bar">
        <button type="button" className="cc-btn cc-btn-stroked" onClick={() => (contactId ? void navigate(`${PATIENT_PATH}/${contactId}`) : void navigate(-1))}>
          Cancel
        </button>
        {canChange ? (
          <button type="button" className="cc-btn" disabled={save.isPending} onClick={submit}>
            Save
          </button>
        ) : null}
      </div>
    </div>
  );
}

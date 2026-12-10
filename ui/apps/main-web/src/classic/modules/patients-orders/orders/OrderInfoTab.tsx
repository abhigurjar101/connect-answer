import { useMutation, useQuery } from "@tanstack/react-query";
import { BadgeDollarSign, Barcode, CalendarPlus, FileStack, Phone, Timer, Truck, UserCheck } from "lucide-react";
import { useEffect, useMemo, useState, type ReactNode } from "react";


import { useWorkspace } from "../../../../app/WorkspaceContext";
import type { Contact } from "../../../../features/contacts/api";
import { assignOrder, inputOf, saveOrder, type Order, type OrderInput } from "../../../../features/orders/api";
import { chooseDeliveryAddress, fetchDeliveryAddress, saveDetails, setOwner, setWarehouse } from "../../../../features/orders/deskApi";
import { APPOINTMENT_STATUS, fetchAppointments, type Appointment } from "../../../../features/scheduling/api";
import { messageOf } from "../../../../lib/api";
import { Checkbox, DataGrid, DateField, FormGrid, SelectField, TextArea, TextField, formatAddress, useClassicToast, type GridColumn } from "../../../components";
import { mdy, mdyTime } from "../shared/format";
import { useBranches, usePeople } from "../shared/lookups";
import { AllFormsDialog } from "./AllFormsDialog";
import { STATUS_OPTIONS, YES_NO, useOrderDetails, useOrderLists, useReferralSources, useRefreshOrder, useWarehouses } from "./data";
import {
  ApprovalDialog,
  CancelAppointmentDialog,
  ChildOrderDialog,
  CopyDialog,
  GenerateClaimDialog,
  ResupplyCampaignDialog,
  ScheduleDialog,
  SplitDialog,
  StatusDialog,
} from "./dialogs";
import { CallTimer, FinancialInfo, PrintShippingDialog } from "./extras";
import { CallingScriptDialog, RxCmnLinkDialog, useBarcodePrint } from "./links";
import { ProductsPanel } from "./ProductsPanel";

/**
 * The old "Order Information" tab: the header line (order number, created on, scheduled
 * date and time) with its round icon buttons, the order fields in four columns, the
 * delivery address, instructions, the appointment history, the products, and the buttons at
 * the bottom (Rx/CMN link, Split Order, Complete Order, Re-Open, Save). Billing/Setup date,
 * referral source, delivered by, technician, STAT and the instructions are the order's
 * working details; the owner and warehouse are the order desk's.
 */

/** The working details this tab edits. */
const INFO_DETAILS = ["billing_setup_date", "referral_source_id", "delivered_by_id", "technician_id", "stat", "scheduling_instructions", "voucher_instructions"] as const;

type Open =
  | { kind: "status"; to: string }
  | { kind: "approval" | "split" | "child" | "copy" | "claim" | "schedule" | "shipping" | "forms" | "resupply" | "rxlink" | "script" }
  | { kind: "cancel-appointment"; appointment: Appointment }
  | null;

function Panel({ title, children, actions }: { title: string; children: ReactNode; actions?: ReactNode }) {
  return (
    <section className="po-panel" aria-label={title}>
      <div className="po-panel-head" style={{ cursor: "default" }}>
        <span>{title}</span>
        {actions ? <span className="po-order-icons">{actions}</span> : null}
      </div>
      <div className="po-panel-body">{children}</div>
    </section>
  );
}

function Round({ title, onClick, children, disabled }: { title: string; onClick?: () => void; children: ReactNode; disabled?: boolean }) {
  return (
    <button type="button" className="po-round" title={title} aria-label={title} onClick={onClick} disabled={disabled || !onClick}>
      {children}
    </button>
  );
}

function AppointmentHistory({ order, onCancel }: { order: Order; onCancel: (appointment: Appointment) => void }) {
  const { tenant } = useWorkspace();
  const appointments = useQuery({
    queryKey: ["classic", "po", "order-appointments", tenant.id, order.id],
    retry: false,
    queryFn: () => fetchAppointments(tenant.id, { order_id: order.id, limit: 100 }),
  });
  const columns: GridColumn<Appointment>[] = [
    { id: "starts_at", header: "Appointment Date/Time", value: (row) => mdyTime(row.starts_at) },
    { id: "ends_at", header: "End Time", value: (row) => mdyTime(row.ends_at) },
    { id: "purpose", header: "Appointment Type", value: (row) => row.purpose || row.mode },
    { id: "status", header: "Status", value: (row) => APPOINTMENT_STATUS[row.status] ?? row.status },
    { id: "address", header: "Address" },
    { id: "time_zone", header: "Timezone" },
    {
      id: "cancel",
      header: "Cancel",
      sortable: false,
      filter: false,
      cell: (row) =>
        ["requested", "booked", "confirmed"].includes(row.status) ? (
          <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => onCancel(row)}>
            Cancel
          </button>
        ) : null,
    },
  ];
  return (
    <DataGrid
      label="Order Appointment History"
      columns={columns}
      rows={appointments.data?.rows ?? []}
      rowKey={(row) => row.id}
      loading={appointments.isPending}
      error={appointments.error ? messageOf(appointments.error) : undefined}
      defaultPageSize={10}
      emptyText="No appointments."
    />
  );
}

export function OrderInfoTab({ order, patient, canChange }: { order: Order; patient: Contact | undefined; canChange: boolean }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const lists = useOrderLists();
  const people = usePeople();
  const branches = useBranches();
  const warehouses = useWarehouses();
  const referrals = useReferralSources();
  const details = useOrderDetails(order.id);
  const barcode = useBarcodePrint(order);
  const address = useQuery({
    queryKey: ["classic", "po", "order-delivery-address", tenant.id, order.id],
    retry: false,
    queryFn: async () => {
      try {
        return await fetchDeliveryAddress(tenant.id, order.id);
      } catch {
        return null;
      }
    },
  });
  const [form, setForm] = useState<OrderInput>(inputOf(order));
  const [assignee, setAssignee] = useState(order.assignee_id ?? "");
  const [owner, setOwnerId] = useState(order.owner_id ?? "");
  const [warehouse, setWarehouseId] = useState(order.warehouse_id ?? "");
  const [extra, setExtra] = useState<Record<string, string>>({});
  const [addressKey, setAddressKey] = useState("");
  const keptExtra = useMemo<Record<string, string>>(() => Object.fromEntries(INFO_DETAILS.map((key) => [key, details.data?.values[key] ?? ""])), [details.data]);
  useEffect(() => setExtra(keptExtra), [keptExtra]);
  const [showFinancial, setShowFinancial] = useState(false);
  const [open, setOpen] = useState<Open>(null);
  const [timer, setTimer] = useState(false);
  useEffect(() => {
    setForm(inputOf(order));
    setAssignee(order.assignee_id ?? "");
    setOwnerId(order.owner_id ?? "");
    setWarehouseId(order.warehouse_id ?? "");
  }, [order]);
  const setDetail = (key: string, value: string) => setExtra((current) => ({ ...current, [key]: value }));
  const changedExtra = Object.fromEntries(Object.entries(extra).filter(([key, value]) => value !== (keptExtra[key] ?? "")));
  const set = (change: Partial<OrderInput>) => setForm((current) => ({ ...current, ...change }));
  const dirty =
    JSON.stringify(form) !== JSON.stringify(inputOf(order)) ||
    assignee !== (order.assignee_id ?? "") ||
    owner !== (order.owner_id ?? "") ||
    warehouse !== (order.warehouse_id ?? "") ||
    Object.keys(changedExtra).length > 0 ||
    addressKey !== "";
  const closed = order.status === "done" || order.status === "cancelled";
  const editable = canChange && !closed;
  const save = useMutation({
    mutationFn: async () => {
      if (JSON.stringify(form) !== JSON.stringify(inputOf(order))) await saveOrder(tenant.id, order.id, form);
      if (assignee !== (order.assignee_id ?? "")) await assignOrder(tenant.id, order.id, assignee || null);
      if (owner !== (order.owner_id ?? "")) await setOwner(tenant.id, order.id, owner || null);
      if (warehouse !== (order.warehouse_id ?? "")) await setWarehouse(tenant.id, order.id, warehouse || null);
      if (Object.keys(changedExtra).length > 0) await saveDetails(tenant.id, order.id, changedExtra);
      if (addressKey) await chooseDeliveryAddress(tenant.id, order.id, addressKey);
    },
    onSuccess: () => {
      toast.success("Order saved successfully.");
      setAddressKey("");
      refresh();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const submit = () => {
    if (!form.order_type) return toast.error("Order Type is required.");
    if (!form.branch_id && branches.options.length > 0) return toast.error("Branch is required.");
    save.mutate();
  };
  const close = () => setOpen(null);
  const patientAddress = patient ? formatAddress({ line1: patient.address, line2: patient.address2, city: patient.city, state: patient.state, postal_code: patient.zip }) : "";

  return (
    <div>
      <Panel
        title="Order Information"
        actions={
          <>
            {timer ? <CallTimer order={order} /> : null}
            <Round title="Call Timer" onClick={() => setTimer(!timer)}>
              <Timer size={16} aria-hidden />
            </Round>
            {order.approval === "pending" ? (
              <Round title="Order Approval" onClick={() => setOpen({ kind: "approval" })}>
                <UserCheck size={16} aria-hidden />
              </Round>
            ) : null}
            <Round title="Print Barcode" onClick={canChange && !barcode.isPending ? () => barcode.mutate() : undefined}>
              <Barcode size={16} aria-hidden />
            </Round>
            <Round title="Calling Script" onClick={() => setOpen({ kind: "script" })}>
              <Phone size={16} aria-hidden />
            </Round>
            {editable ? (
              <Round title="Schedule Appointment" onClick={() => setOpen({ kind: "schedule" })}>
                <CalendarPlus size={16} aria-hidden />
              </Round>
            ) : null}
          </>
        }
      >
        <div className="po-order-info-line">
          <span>
            Order Number: <b>{order.number}</b>
          </span>
          <span>
            Created On: <b>{mdy(order.created_at)}</b>
          </span>
          <span>
            Order Date: <b>{mdy(order.order_date)}</b>
          </span>
          <button type="button" className="cc-icon-button" title="Financial Responsibilities" aria-label="Financial Responsibilities" aria-expanded={showFinancial} onClick={() => setShowFinancial(!showFinancial)}>
            <BadgeDollarSign size={18} aria-hidden />
          </button>
        </div>
        {showFinancial ? <FinancialInfo order={order} /> : null}
        <FormGrid>
          <SelectField label="Order Type" required placeholder="Select" disabled={!editable || order.purpose !== "delivery"} options={lists.optionsOf("order_type")} value={form.order_type ?? ""} onChange={(event) => set({ order_type: event.target.value })} />
          <SelectField
            label="Workflow Status"
            required
            disabled={!canChange}
            options={STATUS_OPTIONS}
            value={order.status}
            onChange={(event) => {
              if (event.target.value !== order.status) setOpen({ kind: "status", to: event.target.value });
            }}
          />
          <SelectField label="Order Owner" required placeholder="Select" disabled={!editable} options={people.options} value={owner} onChange={(event) => setOwnerId(event.target.value)} />
          <SelectField label="Assign To" required placeholder="Select" disabled={!editable} options={people.options} value={assignee} onChange={(event) => setAssignee(event.target.value)} />
          <DateField label="Date Needed" disabled={!editable} value={form.needed_date ?? ""} onChange={(event) => set({ needed_date: event.target.value })} />
          <DateField label="Billing/Setup Date" disabled={!editable} value={extra.billing_setup_date ?? ""} onChange={(event) => setDetail("billing_setup_date", event.target.value)} />
          <SelectField label="Warehouse" placeholder="Select" disabled={!editable} options={warehouses.options} value={warehouse} onChange={(event) => setWarehouseId(event.target.value)} />
          <SelectField label="Branch" required placeholder="Select" disabled={!editable} options={branches.options} value={form.branch_id ?? ""} onChange={(event) => set({ branch_id: event.target.value || null })} />
          <SelectField label="Referral Source" placeholder="Select" disabled={!editable} options={referrals.options} value={extra.referral_source_id ?? ""} onChange={(event) => setDetail("referral_source_id", event.target.value)} />
          <TextField label="Order Legacy ID" maxLength={75} disabled={!editable} value={form.external_id ?? ""} onChange={(event) => set({ external_id: event.target.value })} />
          <SelectField label="Delivered By" placeholder="Select" disabled={!editable} options={people.options} value={extra.delivered_by_id ?? ""} onChange={(event) => setDetail("delivered_by_id", event.target.value)} />
          <SelectField label="Technician" placeholder="Select" disabled={!editable} options={people.options} value={extra.technician_id ?? ""} onChange={(event) => setDetail("technician_id", event.target.value)} />
          <SelectField label="STAT" placeholder="Select" disabled={!editable} options={YES_NO} value={extra.stat ?? ""} onChange={(event) => setDetail("stat", event.target.value)} />
          <Checkbox label="Self Pay" disabled={!editable} checked={Boolean(form.self_pay)} onChange={(event) => set({ self_pay: event.target.checked })} />
        </FormGrid>
      </Panel>
      <Panel title="Address">
        <p>{address.data?.chosen_address || patientAddress || "No address on the patient."}</p>
        <SelectField
          label="Delivery Address (this order only)"
          placeholder={address.data?.chosen_label ? `${address.data.chosen_label} (chosen)` : "The patient's main address"}
          disabled={!editable || !address.data}
          options={(address.data?.options ?? []).map((option) => ({ value: option.key, label: `${option.label}: ${option.text}` }))}
          value={addressKey}
          onChange={(event) => setAddressKey(event.target.value)}
        />
      </Panel>
      <Panel title="Instructions">
        <FormGrid>
          <TextArea label="Order / Scheduling Instructions" rows={2} maxLength={2000} disabled={!editable} value={extra.scheduling_instructions ?? ""} onChange={(event) => setDetail("scheduling_instructions", event.target.value)} />
          <TextArea label="Voucher / Delivery Ticket Instructions" rows={2} maxLength={2000} disabled={!editable} value={extra.voucher_instructions ?? ""} onChange={(event) => setDetail("voucher_instructions", event.target.value)} />
        </FormGrid>
      </Panel>
      <Panel title="Order Appointment History">
        <AppointmentHistory order={order} onCancel={(appointment) => setOpen({ kind: "cancel-appointment", appointment })} />
      </Panel>
      <div style={{ display: "flex", justifyContent: "flex-end", gap: 6, marginBottom: 4 }}>
        {canChange ? (
          <Round title="Print Shipping" onClick={() => setOpen({ kind: "shipping" })}>
            <Truck size={16} aria-hidden />
          </Round>
        ) : null}
        <Round title="All Forms" onClick={() => setOpen({ kind: "forms" })}>
          <FileStack size={16} aria-hidden />
        </Round>
      </div>
      <ProductsPanel order={order} canChange={editable} />
      <div className="po-order-bar">
        <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setOpen({ kind: "rxlink" })}>
          Rx/CMN Link
        </button>
        {canChange && !closed && order.items.length > 1 ? (
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setOpen({ kind: "split" })}>
            Split Order
          </button>
        ) : null}
        {canChange ? (
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setOpen({ kind: "copy" })}>
            Copy Order
          </button>
        ) : null}
        {canChange && order.status === "done" && order.purpose === "delivery" ? (
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setOpen({ kind: "child" })}>
            Pickup / Exchange
          </button>
        ) : null}
        {canChange && order.status === "done" ? (
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setOpen({ kind: "claim" })}>
            Generate Claim
          </button>
        ) : null}
        {canChange && closed ? (
          <button type="button" className="cc-btn cc-btn-accent" onClick={() => setOpen({ kind: "status", to: "open" })}>
            Re-Open
          </button>
        ) : null}
        {editable ? (
          <button type="button" className="cc-btn cc-btn-accent" onClick={() => setOpen({ kind: "status", to: "done" })}>
            Complete Order
          </button>
        ) : null}
        {editable ? (
          <button type="button" className="cc-btn" disabled={!dirty || save.isPending} onClick={submit}>
            Save
          </button>
        ) : null}
      </div>
      {open?.kind === "status" ? <StatusDialog order={order} to={open.to} onClose={() => (open.to === "done" ? setOpen({ kind: "resupply" }) : close())} /> : null}
      {open?.kind === "approval" ? <ApprovalDialog order={order} onClose={close} /> : null}
      {open?.kind === "split" ? <SplitDialog order={order} onClose={close} /> : null}
      {open?.kind === "child" ? <ChildOrderDialog order={order} onClose={close} /> : null}
      {open?.kind === "copy" ? <CopyDialog order={order} onClose={close} /> : null}
      {open?.kind === "claim" ? <GenerateClaimDialog order={order} onClose={close} /> : null}
      {open?.kind === "schedule" ? <ScheduleDialog order={order} onClose={close} /> : null}
      {open?.kind === "shipping" ? <PrintShippingDialog order={order} patient={patient} onClose={close} /> : null}
      {open?.kind === "forms" ? <AllFormsDialog order={order} onClose={close} /> : null}
      {open?.kind === "resupply" && order.status === "done" ? <ResupplyCampaignDialog order={order} onClose={close} /> : null}
      {open?.kind === "rxlink" ? <RxCmnLinkDialog order={order} canChange={canChange} onClose={close} /> : null}
      {open?.kind === "script" ? <CallingScriptDialog onClose={close} /> : null}
      {open?.kind === "cancel-appointment" ? <CancelAppointmentDialog appointment={open.appointment} onClose={close} /> : null}
    </div>
  );
}

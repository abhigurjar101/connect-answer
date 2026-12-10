import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { useWorkspace } from "../../../../../app/WorkspaceContext";
import { endRental, fetchRentals } from "../../../../../features/billing/api";
import type { Contact } from "../../../../../features/contacts/api";
import { fetchEquipment, type EquipmentLine } from "../../../../../features/contacts/recordApi";
import { assignOrder, fetchOrders, inputOf, moveStatus, pickupOrder, PURPOSE_LABEL, saveOrder, STATUS_LABEL, type Order, type OrderItem } from "../../../../../features/orders/api";
import { setOwner } from "../../../../../features/orders/deskApi";
import { messageOf } from "../../../../../lib/api";
import { DataGrid, DateField, Dialog, FormGrid, LoadState, SelectField, TextArea, useClassicAccess, useClassicToast, type GridColumn } from "../../../../components";
import { mdy } from "../../shared/format";
import { useBranches, usePeople } from "../../shared/lookups";
import { orderPath } from "../common";

/**
 * The old Equipments tab: "Order Items" (what the patient has from completed orders), with
 * Create Pick-Up and Create Exchange for the chosen items, and "Pu/Ex Items" (the pickup and
 * exchange orders made so far). Making a pickup or exchange also sets the new order's
 * workflow status, schedule date, owner, assignee and branch, and ends the rentals of the
 * chosen items on the last billing date. The serial numbers are the ones delivered.
 */

export interface PickupExtras {
  status: string;
  scheduleOn: string;
  ownerId: string;
  assigneeId: string;
  branchId: string;
  lastBillingOn: string;
}

export const NO_PICKUP_EXTRAS: PickupExtras = { status: "", scheduleOn: "", ownerId: "", assigneeId: "", branchId: "", lastBillingOn: "" };

/** The serial delivered for an order's item, from the patient's equipment. */
export function serialOf(equipment: EquipmentLine[], orderId: string, code: string): string {
  return equipment
    .filter((line) => line.order_id === orderId && line.code === code && line.serial)
    .map((line) => line.serial)
    .join(", ");
}

/** Sets what the old dialog asked for on the new order; each refusal is reported, the order stays made. */
async function finishPickup(tenantId: string, order: Order, from: EquipmentRow[], extras: PickupExtras, reason: string): Promise<string[]> {
  const failed: string[] = [];
  const attempt = async (what: string, run: () => Promise<unknown>) => {
    try {
      await run();
    } catch (caught) {
      failed.push(`${what}: ${messageOf(caught)}`);
    }
  };
  if (extras.scheduleOn || (extras.branchId && extras.branchId !== order.branch_id)) {
    await attempt("Schedule Date", () => saveOrder(tenantId, order.id, { ...inputOf(order), needed_date: extras.scheduleOn || order.needed_date, branch_id: extras.branchId || order.branch_id }));
  }
  if (extras.status && extras.status !== order.status) await attempt("Workflow Status", () => moveStatus(tenantId, order.id, extras.status, reason));
  if (extras.ownerId) await attempt("Order Owner", () => setOwner(tenantId, order.id, extras.ownerId));
  if (extras.assigneeId) await attempt("Assign To", () => assignOrder(tenantId, order.id, extras.assigneeId));
  if (extras.lastBillingOn) {
    await attempt("Last Billing Date", async () => {
      const sourceId = from[0]!.order.id;
      const rentals = await fetchRentals(tenantId, { order_id: sourceId, limit: 100 });
      const itemIds = new Set(from.map((row) => row.item.id));
      for (const rental of rentals.rows) {
        if (itemIds.has(rental.order_item_id) && rental.status !== "ended") await endRental(tenantId, rental.id, extras.lastBillingOn, reason || "Picked up");
      }
    });
  }
  return failed;
}

export interface EquipmentRow {
  order: Order;
  item: OrderItem;
}

export const REASONS = [
  { value: "not_needed", label: "No longer needed" },
  { value: "broken", label: "Broken or not working" },
  { value: "upgrade", label: "Upgrade" },
  { value: "deceased", label: "Patient deceased" },
  { value: "other", label: "Other" },
];

function PickupDialog({ kind, rows, onClose, onDone }: { kind: "pickup" | "exchange"; rows: EquipmentRow[]; onClose: () => void; onDone: (order: Order) => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [reason, setReason] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [extras, setExtras] = useState<PickupExtras>(NO_PICKUP_EXTRAS);
  const people = usePeople();
  const branches = useBranches();
  const setExtra = (change: Partial<PickupExtras>) => setExtras((current) => ({ ...current, ...change }));
  const orderIds = [...new Set(rows.map((row) => row.order.id))];
  const save = useMutation({
    mutationFn: async () => {
      const label = REASONS.find((option) => option.value === reason)?.label ?? reason;
      const text = [label, note.trim()].filter(Boolean).join(": ");
      const order = (await pickupOrder(tenant.id, orderIds[0]!, kind, rows.map((row) => row.item.id), text)) as Order;
      const failed = order?.id ? await finishPickup(tenant.id, order, rows, extras, label) : [];
      return { order, failed };
    },
    onSuccess: ({ order, failed }) => {
      toast.success(kind === "pickup" ? "Pick-up order created successfully." : "Exchange order created successfully.");
      if (failed.length) toast.error(failed.join(" "));
      onDone(order);
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title={kind === "pickup" ? "Create Pick-Up" : "Create Exchange"}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="cc-btn"
            disabled={save.isPending}
            onClick={() => {
              if (orderIds.length !== 1) {
                setError("Choose items of one order at a time.");
                return;
              }
              if (!reason) {
                setError("Pu/Ex Reason is required.");
                return;
              }
              save.mutate();
            }}
          >
            Save
          </button>
        </>
      }
    >
      <FormGrid>
        <SelectField label="Order No" disabled options={orderIds.map((id) => ({ value: id, label: rows.find((row) => row.order.id === id)!.order.number }))} value={orderIds[0] ?? ""} />
        <SelectField label="Pu/Ex Order Type" disabled options={[{ value: kind, label: PURPOSE_LABEL[kind]! }]} value={kind} />
        <SelectField label="Pu/Ex Reason" required placeholder="Select" options={REASONS} value={reason} onChange={(event) => setReason(event.target.value)} />
        <SelectField
          label="Workflow Status"
          placeholder="Select"
          options={["open", "on_hold"].map((status) => ({ value: status, label: STATUS_LABEL[status]! }))}
          value={extras.status}
          onChange={(event) => setExtra({ status: event.target.value })}
        />
        <DateField label="Schedule Date" value={extras.scheduleOn} onChange={(event) => setExtra({ scheduleOn: event.target.value })} />
        <SelectField label="Order Owner" placeholder="Select" options={people.options} value={extras.ownerId} onChange={(event) => setExtra({ ownerId: event.target.value })} />
        <SelectField label="Assign To" placeholder="Select" options={people.options} value={extras.assigneeId} onChange={(event) => setExtra({ assigneeId: event.target.value })} />
        <SelectField label="Branch" placeholder="Select" options={branches.options} value={extras.branchId} onChange={(event) => setExtra({ branchId: event.target.value })} />
        <DateField label="Last Billing Date" value={extras.lastBillingOn} onChange={(event) => setExtra({ lastBillingOn: event.target.value })} />
      </FormGrid>
      <TextArea label="Notes" rows={2} value={note} onChange={(event) => setNote(event.target.value)} />
      <p className="pt-muted">Items: {rows.map((row) => `${row.item.code} x${row.item.quantity}`).join(", ")}</p>
      {error ? (
        <div className="cc-alert" data-tone="error" role="alert">
          {error}
        </div>
      ) : null}
    </Dialog>
  );
}

export function EquipmentsTab({ contact }: { contact: Contact }) {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const navigate = useNavigate();
  const client = useQueryClient();
  const [chosen, setChosen] = useState<Record<string, boolean>>({});
  const [making, setMaking] = useState<"pickup" | "exchange" | null>(null);
  const orders = useQuery({
    queryKey: ["classic", "po", "patient-orders", tenant.id, contact.id, "equipment"],
    retry: false,
    queryFn: () => fetchOrders(tenant.id, { contact_id: contact.id, limit: 200 }),
  });
  const equipment = useQuery({
    queryKey: ["classic", "po", "equipment", tenant.id, contact.id],
    retry: false,
    queryFn: () => fetchEquipment(tenant.id, contact.id),
  });
  const all = orders.data?.rows ?? [];
  const items: EquipmentRow[] = all.filter((order) => order.status === "done" && order.purpose === "delivery").flatMap((order) => order.items.map((item) => ({ order, item })));
  const pickups = all.filter((order) => order.purpose === "pickup" || order.purpose === "exchange");
  const picked = items.filter((row) => chosen[row.item.id]);
  const canChange = access.canWrite("orders.change") && contact.active;

  const itemColumns: GridColumn<EquipmentRow>[] = [
    {
      id: "pick",
      header: "",
      sortable: false,
      filter: false,
      width: 36,
      value: () => "",
      cell: (row) => (
        <input type="checkbox" aria-label={`Choose ${row.item.code}`} checked={Boolean(chosen[row.item.id])} onChange={(event) => setChosen({ ...chosen, [row.item.id]: event.target.checked })} />
      ),
    },
    { id: "order", header: "Order #", value: (row) => row.order.number, cell: (row) => <Link to={orderPath(row.order.id)}>{row.order.number}</Link> },
    { id: "code", header: "HCPCS", value: (row) => row.item.code },
    { id: "quantity", header: "QTY", value: (row) => row.item.quantity, align: "right" },
    { id: "price_type", header: "Type", value: (row) => row.item.price_type },
    { id: "delivered", header: "Delivered On", value: (row) => row.order.status_changed_at ?? "", cell: (row) => mdy(row.order.status_changed_at) },
    { id: "serial", header: "Serial No.", value: (row) => serialOf(equipment.data ?? [], row.order.id, row.item.code) },
  ];
  const pickupColumns: GridColumn<Order>[] = [
    { id: "number", header: "Order #", cell: (row) => <Link to={orderPath(row.id)}>{row.number}</Link> },
    { id: "purpose", header: "Pu/Ex Order Type", value: (row) => PURPOSE_LABEL[row.purpose] ?? row.purpose },
    { id: "items", header: "HCPCS", value: (row) => row.items.map((item) => item.code).join(", ") },
    { id: "status", header: "Status", value: (row) => STATUS_LABEL[row.status] ?? row.status },
    { id: "order_date", header: "Date", value: (row) => row.order_date, cell: (row) => mdy(row.order_date) },
  ];

  return (
    <LoadState loading={orders.isPending} error={orders.error} onRetry={() => void orders.refetch()}>
      <section className="po-panel" aria-label="Order Items">
        <div className="po-panel-head" style={{ display: "flex" }}>
          <span>Order Items ({items.length})</span>
          <span style={{ flex: 1 }} />
          {canChange ? (
            <>
              <button type="button" className="cc-btn po-small" disabled={picked.length === 0} onClick={() => setMaking("pickup")}>
                Create Pick-Up
              </button>{" "}
              <button type="button" className="cc-btn po-small" disabled={picked.length === 0} onClick={() => setMaking("exchange")}>
                Create Exchange
              </button>
            </>
          ) : null}
        </div>
        <div className="po-panel-body">
          <DataGrid label="Order Items" columns={itemColumns} rows={items} rowKey={(row) => row.item.id} defaultPageSize={25} />
        </div>
      </section>
      <section className="po-panel" aria-label="Pu/Ex Items">
        <div className="po-panel-head">Pu/Ex Items ({pickups.length})</div>
        <div className="po-panel-body">
          <DataGrid label="Pu/Ex Items" columns={pickupColumns} rows={pickups} rowKey={(row) => row.id} defaultPageSize={10} onRowClick={(row) => void navigate(orderPath(row.id))} />
        </div>
      </section>
      {making ? (
        <PickupDialog
          kind={making}
          rows={picked}
          onClose={() => setMaking(null)}
          onDone={(order) => {
            setMaking(null);
            setChosen({});
            void client.invalidateQueries({ queryKey: ["classic", "po", "patient-orders"] });
            if (order?.id) void navigate(orderPath(order.id));
          }}
        />
      ) : null}
    </LoadState>
  );
}

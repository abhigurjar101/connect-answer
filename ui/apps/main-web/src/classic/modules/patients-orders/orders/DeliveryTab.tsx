import { useMutation, useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { readBase64, uploadDocument } from "../../../../features/documents/api";
import {
  deliver,
  DELIVERY_METHOD,
  fetchDelivery,
  fetchShipments,
  planDelivery,
  recordProof,
  refreshShipment,
  SHIPMENT_STATUS,
  voidShipment,
  type DeliveryMethod,
  type Order,
  type Shipment,
} from "../../../../features/orders/api";
import { addTracking, saveDetails } from "../../../../features/orders/deskApi";
import { fetchAppointments } from "../../../../features/scheduling/api";
import { messageOf } from "../../../../lib/api";
import { DataGrid, Dialog, FileUpload, FormGrid, LoadState, SelectField, TextArea, TextField, useConfirm, useClassicToast, type GridColumn } from "../../../components";
import { mdy, mdyTime, money } from "../shared/format";
import { usePeople } from "../shared/lookups";
import { useOrderDetails, usePatient, useRefreshOrder, useResources } from "./data";

/**
 * The old "Delivery Instructions" tab: Delivery Method, the schedule start and end (from
 * the order's appointment), the actual delivery date and time, delivery instructions,
 * Shipping Information (carrier, tracking no., status) and VGM Information. Technician,
 * actual delivery tech, resource and the VGM fields are the order's working details; "Add
 * Tracking" records a parcel shipped outside the app, which is then tracked like the others.
 */

const DELIVERY_DETAILS = ["technician_id", "delivery_tech_id", "delivery_resource_id", "vgm_shipping_id", "vgm_confirmation", "vgm_delivery"] as const;

function AddTrackingDialog({ order, onClose }: { order: Order; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const patient = usePatient(order.contact_id);
  const [carrier, setCarrier] = useState("");
  const [number, setNumber] = useState("");
  const [service, setService] = useState("");
  const person = patient.data;
  const add = useMutation({
    mutationFn: () =>
      addTracking(tenant.id, order.id, {
        carrier: carrier.trim(),
        tracking_number: number.trim(),
        service: service.trim(),
        ship_to: { name: `${person?.first_name ?? ""} ${person?.last_name ?? ""}`.trim(), line1: person?.address ?? "", line2: person?.address2 ?? "", city: person?.city ?? "", state: person?.state ?? "", postal_code: person?.zip ?? "", phone: person?.phone || person?.mobile || "" },
      }),
    onSuccess: () => {
      toast.success("Tracking added successfully.");
      refresh();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const noAddress = Boolean(person) && !(person?.address && person.city && person.state && person.zip);
  return (
    <Dialog
      title="Add Tracking"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn" disabled={!carrier.trim() || number.trim().length < 4 || !person || noAddress || add.isPending} onClick={() => add.mutate()}>
            Save
          </button>
        </>
      }
    >
      {noAddress ? (
        <div className="cc-alert" data-tone="error" role="alert">
          The patient needs a whole address before a shipment is recorded.
        </div>
      ) : null}
      <FormGrid>
        <TextField label="Carrier" required maxLength={40} placeholder="UPS, FedEx, USPS..." value={carrier} onChange={(event) => setCarrier(event.target.value)} />
        <TextField label="Tracking No." required maxLength={40} value={number} onChange={(event) => setNumber(event.target.value)} />
        <TextField label="Service" maxLength={60} value={service} onChange={(event) => setService(event.target.value)} />
      </FormGrid>
    </Dialog>
  );
}

export function DeliveryTab({ order, canChange }: { order: Order; canChange: boolean }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const confirm = useConfirm();
  const refresh = useRefreshOrder();
  const delivery = useQuery({ queryKey: ["classic", "po", "order-delivery", tenant.id, order.id], retry: false, queryFn: () => fetchDelivery(tenant.id, order.id) });
  const shipments = useQuery({ queryKey: ["classic", "po", "order-shipments", tenant.id, order.id], retry: false, queryFn: () => fetchShipments(tenant.id, order.id) });
  const appointments = useQuery({ queryKey: ["classic", "po", "order-appointments", tenant.id, order.id], retry: false, queryFn: () => fetchAppointments(tenant.id, { order_id: order.id, limit: 100 }) });
  const [method, setMethod] = useState<DeliveryMethod | "">("");
  const [note, setNote] = useState("");
  const [tracking, setTracking] = useState(false);
  const people = usePeople();
  const resources = useResources();
  const details = useOrderDetails(order.id);
  const kept = details.data?.values;
  const [extra, setExtra] = useState<Record<string, string>>({});
  useEffect(() => setExtra(Object.fromEntries(DELIVERY_DETAILS.map((key) => [key, kept?.[key] ?? ""]))), [kept]);
  const setDetail = (key: string, value: string) => setExtra((current) => ({ ...current, [key]: value }));
  const changedExtra = Object.fromEntries(Object.entries(extra).filter(([key, value]) => value !== (kept?.[key] ?? "")));
  useEffect(() => {
    setMethod((delivery.data?.method as DeliveryMethod | undefined) ?? "");
    setNote(delivery.data?.note ?? "");
  }, [delivery.data]);
  const live = (appointments.data?.rows ?? []).find((row) => !["cancelled", "no_show"].includes(row.status));
  const plan = useMutation({
    mutationFn: async () => {
      if (Object.keys(changedExtra).length > 0) await saveDetails(tenant.id, order.id, changedExtra);
      if (method) await planDelivery(tenant.id, order.id, { method, note: note.trim(), appointment_id: live?.id ?? null });
    },
    onSuccess: () => {
      toast.success("Delivery saved successfully.");
      refresh();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const delivered = useMutation({
    mutationFn: () => deliver(tenant.id, order.id, (method || null) as DeliveryMethod | null, note.trim()),
    onSuccess: () => {
      toast.success("Order marked delivered.");
      refresh();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const proof = useMutation({
    mutationFn: async (file: File) => {
      const data = await readBase64(file);
      const document = await uploadDocument(tenant.id, { owner_type: "order", owner_id: order.id, kind: "POD", title: file.name, content_type: file.type || "application/pdf", data });
      return recordProof(tenant.id, order.id, document.id, "");
    },
    onSuccess: () => {
      toast.success("Proof of delivery saved.");
      refresh();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const shipment = useMutation({
    mutationFn: ({ row, action }: { row: Shipment; action: "refresh" | "void" }) => (action === "refresh" ? refreshShipment(tenant.id, row.id) : voidShipment(tenant.id, row.id)),
    onSuccess: (_found, { action }) => {
      toast.success(action === "refresh" ? "Tracking updated." : "Label voided.");
      refresh();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const columns: GridColumn<Shipment>[] = [
    { id: "carrier", header: "Carrier" },
    { id: "service", header: "Service" },
    { id: "tracking_number", header: "Tracking No." },
    { id: "status", header: "Status", value: (row) => SHIPMENT_STATUS[row.status] ?? row.status },
    { id: "rate_cents", header: "Rate", align: "right", value: (row) => money(row.rate_cents) },
    { id: "delivered_at", header: "Delivered", value: (row) => mdyTime(row.delivered_at) },
    { id: "created_at", header: "Created On", value: (row) => mdy(row.created_at) },
    {
      id: "actions",
      header: "Actions",
      sortable: false,
      filter: false,
      cell: (row) =>
        canChange && row.status !== "voided" ? (
          <span style={{ display: "inline-flex", gap: 4 }}>
            <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => shipment.mutate({ row, action: "refresh" })}>
              Track
            </button>
            <button
              type="button"
              className="cc-btn cc-btn-stroked po-small"
              onClick={async () => {
                if (await confirm({ message: "Void this shipping label?", danger: true })) shipment.mutate({ row, action: "void" });
              }}
            >
              Void
            </button>
          </span>
        ) : null,
    },
  ];
  const done = Boolean(delivery.data?.delivered_at);
  return (
    <div>
      <section className="po-panel" aria-label="Delivery Method">
        <div className="po-panel-head" style={{ cursor: "default" }}>
          Delivery Method
        </div>
        <div className="po-panel-body">
          <LoadState loading={delivery.isPending} error={delivery.error}>
            <FormGrid>
              <SelectField
                label="Delivered By"
                required
                placeholder="Select"
                disabled={!canChange || done}
                options={Object.entries(DELIVERY_METHOD).map(([value, label]) => ({ value, label }))}
                value={method}
                onChange={(event) => setMethod(event.target.value as DeliveryMethod)}
              />
              <TextField label="Schedule Start Date" readOnly value={live ? mdyTime(live.starts_at) : ""} />
              <TextField label="Schedule End Date" readOnly value={live ? mdyTime(live.ends_at) : ""} />
              <TextField label="Timezone" readOnly value={live?.time_zone ?? ""} />
              <TextField label="Actual Delivery Date" readOnly value={mdyTime(delivery.data?.delivered_at)} />
              <SelectField label="Technician" placeholder="Select" disabled={!canChange || done} options={people.options} value={extra.technician_id ?? ""} onChange={(event) => setDetail("technician_id", event.target.value)} />
              <SelectField label="Actual Delivery Tech" placeholder="Select" disabled={!canChange} options={people.options} value={extra.delivery_tech_id ?? ""} onChange={(event) => setDetail("delivery_tech_id", event.target.value)} />
              <SelectField label="Resource" placeholder="Select" disabled={!canChange || done} options={resources.options} value={extra.delivery_resource_id ?? ""} onChange={(event) => setDetail("delivery_resource_id", event.target.value)} />
            </FormGrid>
          </LoadState>
        </div>
      </section>
      <section className="po-panel" aria-label="Delivery Instructions">
        <div className="po-panel-head" style={{ cursor: "default" }}>
          Delivery Instructions
        </div>
        <div className="po-panel-body">
          <TextArea label="Delivery Instructions" rows={3} disabled={!canChange || done} value={note} onChange={(event) => setNote(event.target.value)} />
          {canChange ? (
            <>
              <h3 className="po-section-title">Proof of Delivery</h3>
              {delivery.data?.proof_document_id ? <p>Proof of delivery is on file in the order's documents.</p> : null}
              <FileUpload accept=".pdf,.png,.jpg,.jpeg" maxMb={25} onFiles={(files) => files[0] && proof.mutate(files[0])} />
            </>
          ) : null}
        </div>
      </section>
      <section className="po-panel" aria-label="Shipping Information">
        <div className="po-panel-head" style={{ cursor: "default" }}>
          Shipping Information
          {canChange && !done ? (
            <button type="button" className="cc-btn po-small" style={{ marginLeft: "auto" }} onClick={() => setTracking(true)}>
              Add Tracking
            </button>
          ) : null}
        </div>
        <div className="po-panel-body">
          <DataGrid label="Shipments" columns={columns} rows={shipments.data ?? []} rowKey={(row) => row.id} loading={shipments.isPending} error={shipments.error ? messageOf(shipments.error) : undefined} defaultPageSize={10} emptyText="No shipments." />
        </div>
      </section>
      <section className="po-panel" aria-label="VGM Information">
        <div className="po-panel-head" style={{ cursor: "default" }}>
          VGM Information
        </div>
        <div className="po-panel-body">
          <FormGrid>
            <TextField label="VGM Shipping ID" maxLength={100} disabled={!canChange} value={extra.vgm_shipping_id ?? ""} onChange={(event) => setDetail("vgm_shipping_id", event.target.value)} />
            <TextField label="VGM Confirmation" maxLength={100} disabled={!canChange} value={extra.vgm_confirmation ?? ""} onChange={(event) => setDetail("vgm_confirmation", event.target.value)} />
            <TextField label="VGM Delivery" maxLength={100} disabled={!canChange} value={extra.vgm_delivery ?? ""} onChange={(event) => setDetail("vgm_delivery", event.target.value)} />
          </FormGrid>
        </div>
      </section>
      {canChange && !done ? (
        <div className="po-order-bar">
          <button type="button" className="cc-btn cc-btn-accent" disabled={delivered.isPending} onClick={() => delivered.mutate()}>
            Mark Delivered
          </button>
          <button type="button" className="cc-btn" disabled={(!method && Object.keys(changedExtra).length === 0) || plan.isPending} onClick={() => plan.mutate()}>
            Save
          </button>
        </div>
      ) : null}
      {canChange && done && Object.keys(changedExtra).length > 0 ? (
        <div className="po-order-bar">
          <button type="button" className="cc-btn" disabled={plan.isPending} onClick={() => plan.mutate()}>
            Save
          </button>
        </div>
      ) : null}
      {tracking ? <AddTrackingDialog order={order} onClose={() => setTracking(false)} /> : null}

    </div>
  );
}

import { addWorkNoteApiV1TenantsTenantIdWorkqueueNotesPost } from "@connect/api-contracts";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { makeClaims } from "../../../../features/billing/api";
import {
  copyOrder,
  decideApproval,
  moveStatus,
  pickupOrder,
  splitOrder,
  APPROVAL_LABEL,
  type Order,
} from "../../../../features/orders/api";

import { enrol, fetchEnrolments, fetchPrograms } from "../../../../features/resupply/api";
import { bookAppointment, fetchResources, fetchSlots, fetchTypes, moveAppointment, type Appointment } from "../../../../features/scheduling/api";
import { guarded } from "../../../../lib/access";
import { messageOf } from "../../../../lib/api";
import { Checkbox, DateField, Dialog, FormGrid, LoadState, SelectField, TextArea, TextField, useClassicToast } from "../../../components";
import { mdyTime, todayIso } from "../shared/format";
import { ORDER_PATH, STATUS_OPTIONS, statusLabel, usePatient, useRefreshOrder } from "./data";

/** The order page's dialogs, each as the old one was: a blue title, the fields, Cancel and
 *  the action at the bottom right. */

function Buttons({ onClose, onSave, saving, label = "Save", disabled = false }: { onClose: () => void; onSave: () => void; saving: boolean; label?: string; disabled?: boolean }) {
  return (
    <>
      <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
        Cancel
      </button>
      <button type="button" className="cc-btn" disabled={saving || disabled} onClick={onSave}>
        {label}
      </button>
    </>
  );
}

/** Workflow Status: moving the order to another status, with the reason the old status
 *  change asked for. Error checks block the move and are listed. */
export function StatusDialog({ order, to, onClose }: { order: Order; to: string; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const [reason, setReason] = useState("");
  const [blocked, setBlocked] = useState<string[]>([]);
  const move = useMutation({
    mutationFn: () => moveStatus(tenant.id, order.id, to, reason.trim()),
    onSuccess: (moved) => {
      const errors = moved.checks.results.filter((result) => result.severity === "error" && result.state !== "passed");
      if (moved.checks.blocked) {
        setBlocked(errors.map((result) => `${result.label}: ${result.detail}`));
        return;
      }
      toast.success(`Order moved to ${statusLabel(to)}.`);
      refresh();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog title={`Change Workflow Status to ${statusLabel(to)}`} onClose={onClose} actions={<Buttons onClose={onClose} onSave={() => move.mutate()} saving={move.isPending} />}>
      {blocked.length ? (
        <div className="cc-alert" data-tone="error" role="alert">
          <strong>The order cannot move yet:</strong>
          <ul>
            {blocked.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </div>
      ) : null}
      <TextArea label="Reason" rows={3} value={reason} onChange={(event) => setReason(event.target.value)} />
    </Dialog>
  );
}

/** The old "Order Approval" dialog (orders of a type that waits for approval). */
export function ApprovalDialog({ order, onClose }: { order: Order; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const [note, setNote] = useState("");
  const decide = useMutation({
    mutationFn: (decision: "approve" | "reject") => decideApproval(tenant.id, order.id, decision, note.trim()),
    onSuccess: (_found, decision) => {
      toast.success(decision === "approve" ? "Order approved successfully." : "Order rejected.");
      refresh();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Order Approval"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn cc-btn-warn" disabled={decide.isPending} onClick={() => decide.mutate("reject")}>
            Reject
          </button>
          <button type="button" className="cc-btn" disabled={decide.isPending} onClick={() => decide.mutate("approve")}>
            Approve
          </button>
        </>
      }
    >
      <p>
        Approval Status: <strong>{APPROVAL_LABEL[order.approval] ?? (order.approval || "Not needed")}</strong>
      </p>
      <TextArea label="Notes" rows={3} value={note} onChange={(event) => setNote(event.target.value)} />
    </Dialog>
  );
}

/** The old split-order dialog: tick the products that go to a new order. */
export function SplitDialog({ order, onClose }: { order: Order; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const navigate = useNavigate();
  const [picked, setPicked] = useState<string[]>([]);
  const split = useMutation({
    mutationFn: () => splitOrder(tenant.id, order.id, picked),
    onSuccess: (made) => {
      toast.success("Order split successfully.");
      refresh();
      onClose();
      void navigate(`${ORDER_PATH}/${made.child.id}`);
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Split Order"
      onClose={onClose}
      actions={<Buttons onClose={onClose} onSave={() => split.mutate()} saving={split.isPending} label="Split Order" disabled={picked.length === 0 || picked.length === order.items.length} />}
    >
      <p>Select the products to move to a new order.</p>
      {order.items.map((item) => (
        <Checkbox
          key={item.id}
          label={`${item.code} (Qty ${item.quantity})`}
          checked={picked.includes(item.id)}
          onChange={(event) => setPicked(event.target.checked ? [...picked, item.id] : picked.filter((id) => id !== item.id))}
        />
      ))}
    </Dialog>
  );
}

/** "Select Child Order Types": a pickup or exchange order made from a completed order. */
export function ChildOrderDialog({ order, onClose }: { order: Order; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const navigate = useNavigate();
  const [kind, setKind] = useState<"pickup" | "exchange">("pickup");
  const [picked, setPicked] = useState<string[]>(order.items.map((item) => item.id));
  const [reason, setReason] = useState("");
  const make = useMutation({
    mutationFn: () => pickupOrder(tenant.id, order.id, kind, picked, reason.trim()),
    onSuccess: (made) => {
      toast.success(kind === "pickup" ? "Pickup order created successfully." : "Exchange order created successfully.");
      onClose();
      const id = made.id;
      if (id) void navigate(`${ORDER_PATH}/${id}`);
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog title="Select Child Order Types" onClose={onClose} actions={<Buttons onClose={onClose} onSave={() => make.mutate()} saving={make.isPending} disabled={picked.length === 0} />}>
      <SelectField
        label="Child Order Type"
        options={[
          { value: "pickup", label: "Pickup Order" },
          { value: "exchange", label: "Exchange" },
        ]}
        value={kind}
        onChange={(event) => setKind(event.target.value as "pickup" | "exchange")}
      />
      {order.items.map((item) => (
        <Checkbox
          key={item.id}
          label={`${item.code} (Qty ${item.quantity})`}
          checked={picked.includes(item.id)}
          onChange={(event) => setPicked(event.target.checked ? [...picked, item.id] : picked.filter((id) => id !== item.id))}
        />
      ))}
      <TextArea label="Reason" rows={2} value={reason} onChange={(event) => setReason(event.target.value)} />
    </Dialog>
  );
}

/** Copy Order: a new order like this one. */
export function CopyDialog({ order, onClose }: { order: Order; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const navigate = useNavigate();
  const [status, setStatus] = useState("open");
  const [withItems, setWithItems] = useState(true);
  const [reason, setReason] = useState("");
  const copy = useMutation({
    mutationFn: () => copyOrder(tenant.id, order.id, { status, with_items: withItems, reason: reason.trim() }),
    onSuccess: (made) => {
      toast.success("Order copied successfully.");
      onClose();
      const id = made.id;
      if (id) void navigate(`${ORDER_PATH}/${id}`);
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog title="Copy Order" onClose={onClose} actions={<Buttons onClose={onClose} onSave={() => copy.mutate()} saving={copy.isPending} label="Copy" />}>
      <FormGrid>
        <SelectField label="Workflow Status" options={STATUS_OPTIONS.filter((option) => option.value === "open" || option.value === "on_hold")} value={status} onChange={(event) => setStatus(event.target.value)} />
        <Checkbox label="Copy products" checked={withItems} onChange={(event) => setWithItems(event.target.checked)} />
      </FormGrid>
      <TextArea label="Reason" rows={2} value={reason} onChange={(event) => setReason(event.target.value)} />
    </Dialog>
  );
}

/** The old generate-claim confirmation. */
export function GenerateClaimDialog({ order, onClose }: { order: Order; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const patient = usePatient(order.contact_id);
  const [openEmail, setOpenEmail] = useState(false);
  const make = useMutation({
    mutationFn: () => makeClaims(tenant.id, order.id),
    onSuccess: (claims) => {
      toast.success(claims.length ? `${claims.length} claim(s) generated successfully.` : "No claim was needed.");
      refresh();
      onClose();
      // "Open email": a new message in the person's own mail program, to the patient, naming
      // only the order number.
      if (openEmail && patient.data?.email) window.open(`mailto:${encodeURIComponent(patient.data.email)}?subject=${encodeURIComponent(`Your order ${order.number}`)}`);
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog title="Confirmation" onClose={onClose} actions={<Buttons onClose={onClose} onSave={() => make.mutate()} saving={make.isPending} label="Yes" />}>
      <p>Do you want to generate the claim for order {order.number}?</p>
      <Checkbox label="Open email" disabled={!patient.data?.email} checked={openEmail} onChange={(event) => setOpenEmail(event.target.checked)} />
      {patient.data && !patient.data.email ? <p className="cc-field-hint">The patient has no email address.</p> : null}
    </Dialog>
  );
}

/** "Schedule Appointment" (the old office, scheduled and route queue booking dialogs share
 *  this: appointment type, resource, a free slot, note). */
export function ScheduleDialog({ order, onClose, title = "Schedule Appointment" }: { order: Order; onClose: () => void; title?: string }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const [typeId, setTypeId] = useState("");
  const [resourceId, setResourceId] = useState("");
  const [day, setDay] = useState(todayIso());
  const [slot, setSlot] = useState("");
  const [address, setAddress] = useState("");
  const [eventType, setEventType] = useState("Delivery");
  const [note, setNote] = useState("");
  const types = useQuery({ queryKey: ["classic", "po", "appointment-types", tenant.id], retry: false, queryFn: () => fetchTypes(tenant.id) });
  const resources = useQuery({ queryKey: ["classic", "po", "resources", tenant.id], retry: false, queryFn: () => fetchResources(tenant.id, { limit: 200 }) });
  const slots = useQuery({
    queryKey: ["classic", "po", "slots", tenant.id, typeId, resourceId, day],
    enabled: Boolean(typeId && day),
    retry: false,
    queryFn: () => fetchSlots(tenant.id, { type_id: typeId, first_day: day, last_day: day, ...(resourceId ? { resource_id: resourceId } : {}), limit: 100 }),
  });
  const book = useMutation({
    mutationFn: async () => {
      const booked = await bookAppointment(tenant.id, {
        record_type: "order",
        record_id: order.id,
        order_id: order.id,
        contact_id: order.contact_id,
        type_id: typeId,
        starts_at: slot,
        resource_id: resourceId || null,
        branch_id: order.branch_id,
        address,
        purpose: eventType.trim() || "delivery",
      });
      if (note.trim()) {
        await guarded("workqueue.change", "writing notes", () =>
          addWorkNoteApiV1TenantsTenantIdWorkqueueNotesPost(tenant.id, { record_type: "appointment", record_id: booked.id, text: note.trim() }),
        );
      }
      return booked;
    },
    onSuccess: () => {
      toast.success("Appointment booked successfully.");
      refresh();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const typeList = types.data ?? [];
  const slotRows = slots.data?.rows ?? [];
  return (
    <Dialog title={title} onClose={onClose} width={640} actions={<Buttons onClose={onClose} onSave={() => book.mutate()} saving={book.isPending} label="Book" disabled={!typeId || !slot} />}>
      <FormGrid>
        <TextField label="Order#" value={order.number} readOnly />
        <SelectField label="Appointment Type" required placeholder="Select" options={typeList.map((type) => ({ value: type.id, label: type.name }))} value={typeId} onChange={(event) => setTypeId(event.target.value)} />
        <SelectField
          label="Resource"
          placeholder="Any"
          options={(resources.data?.rows ?? []).map((resource) => ({ value: resource.id, label: resource.name }))}
          value={resourceId}
          onChange={(event) => setResourceId(event.target.value)}
        />
        <DateField label="Appointment Date" value={day} onChange={(event) => setDay(event.target.value)} />
        <SelectField
          label="Appointment Time"
          required
          placeholder={slots.isFetching ? "Loading..." : "Select"}
          options={slotRows.map((row) => ({ value: row.starts_at, label: mdyTime(row.starts_at) }))}
          value={slot}
          onChange={(event) => setSlot(event.target.value)}
        />
        <TextField label="Address" value={address} onChange={(event) => setAddress(event.target.value)} />
        <TextField label="Event Type" maxLength={60} value={eventType} onChange={(event) => setEventType(event.target.value)} />
        <TextField label="Facility Date/Time" readOnly value={slot ? mdyTime(slot) : ""} />
      </FormGrid>
      <TextArea label="Note" rows={2} maxLength={4000} value={note} onChange={(event) => setNote(event.target.value)} />
    </Dialog>
  );
}

/** "Cancel Order Appointment": the reason and notes. */
export function CancelAppointmentDialog({ appointment, onClose }: { appointment: Appointment; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const [reason, setReason] = useState("");
  const [notes, setNotes] = useState("");
  const cancel = useMutation({
    mutationFn: () => moveAppointment(tenant.id, appointment.id, "cancelled", [reason, notes.trim()].filter(Boolean).join(": ")),
    onSuccess: () => {
      toast.success("Appointment cancelled successfully.");
      refresh();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog title="Cancel Order Appointment" onClose={onClose} actions={<Buttons onClose={onClose} onSave={() => cancel.mutate()} saving={cancel.isPending} disabled={!reason} />}>
      <SelectField
        label="Cancel Reason"
        required
        placeholder="Select"
        options={["Patient request", "Patient not available", "Rescheduled", "Order cancelled", "Other"].map((text) => ({ value: text, label: text }))}
        value={reason}
        onChange={(event) => setReason(event.target.value)}
      />
      <TextArea label="Notes" rows={3} value={notes} onChange={(event) => setNotes(event.target.value)} />
    </Dialog>
  );
}

/** "Resupply Subscribe Campaign", asked after an order completes in the old app: enrols the
 *  patient in a resupply program from this order. A patient already enrolled is not asked. */
export function ResupplyCampaignDialog({ order, onClose }: { order: Order; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [programId, setProgramId] = useState("");
  const found = useQuery({
    queryKey: ["classic", "po", "resupply-offer", tenant.id, order.contact_id],
    retry: false,
    queryFn: async () => {
      try {
        const [programs, enrolled] = await Promise.all([fetchPrograms(tenant.id, { limit: 100 }), fetchEnrolments(tenant.id, { contact_id: order.contact_id, status: "active", limit: 1 })]);
        return { programs: programs.rows.filter((program) => program.active !== false), enrolled: enrolled.total > 0 };
      } catch {
        return { programs: [], enrolled: false };
      }
    },
  });
  const subscribe = useMutation({
    mutationFn: () => enrol(tenant.id, { program_id: programId, contact_id: order.contact_id, order_id: order.id, branch_id: order.branch_id }),
    onSuccess: () => {
      toast.success("Patient subscribed to the resupply campaign.");
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const programs = useMemo(() => found.data?.programs ?? [], [found.data]);
  useEffect(() => {
    if (found.data && (found.data.enrolled || found.data.programs.length === 0)) onClose();
  }, [found.data, onClose]);
  useEffect(() => {
    if (programs.length === 1 && !programId) setProgramId(programs[0]!.id);
  }, [programs, programId]);
  return (
    <Dialog
      title="Resupply Subscribe Campaign"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            No
          </button>
          <button type="button" className="cc-btn" disabled={!programId || subscribe.isPending} onClick={() => subscribe.mutate()}>
            Yes
          </button>
        </>
      }
    >
      <LoadState loading={found.isPending} error={null}>
        <p>Patient is eligible to be subscribed to a resupply campaign.</p>
        {programs.length > 1 ? <SelectField label="Campaign" required placeholder="Select" options={programs.map((program) => ({ value: program.id, label: program.name }))} value={programId} onChange={(event) => setProgramId(event.target.value)} /> : null}
      </LoadState>
    </Dialog>
  );
}

/** Status options the Workflow Status dropdown offers from the current status. */
export function nextStatuses(order: Order) {
  return STATUS_OPTIONS.filter((option) => option.value !== order.status);
}

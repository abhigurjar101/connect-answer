import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Link } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import {
  APPOINTMENT_STATUS,
  MODE,
  moveAppointment,
  rescheduleAppointment,
  type Appointment,
  type AppointmentType,
  type Resource,
} from "../../../../features/scheduling/api";
import { fetchSuggestions, reassignAppointment } from "../../../../features/scheduling/routesApi";
import type { Order } from "../../../../features/orders/api";
import { messageOf } from "../../../../lib/api";
import { Dialog } from "../../../components/Dialog";
import { DateField, SelectField, TextArea, TextField } from "../../../components/Fields";
import { StatusChip } from "../../../components/StatusChip";
import { useClassicToast } from "../../../components/Toasts";
import { dateText, orderPath, timeText, todayIso, useListOptions, withReason, zonedToIso } from "./shared";

/**
 * The old calendar's appointment pieces: the quick-info card (`calendar-summary`), and the
 * dialogs it opens: Patient No Show, Reassign User, Reschedule Appt. and Cancel Appt.
 */

/** Statuses an appointment can still be acted on in (the old booked, rescheduled, reviewed, routed). */
export const OPEN_STATUSES = ["requested", "booked", "confirmed", "en_route"];

export interface Lookups {
  resources: Resource[];
  types: AppointmentType[];
  patients: Map<string, string>;
  orders: Map<string, Order>;
  branchName: (id: string | null) => string;
}

export function patientOf(appointment: Appointment, patients: Map<string, string>): string {
  return (appointment.contact_id && patients.get(appointment.contact_id)) || "Patient";
}

export function orderLabel(appointment: Appointment, orders: Map<string, Order>): string {
  if (!appointment.order_id) return "";
  return orders.get(appointment.order_id)?.number ?? "Order";
}

const resourceName = (resources: Resource[], id: string | null) =>
  (id && resources.find((item) => item.id === id)?.name) || "";

/** The quick-info card shown when an appointment on the calendar is clicked. */
export function AppointmentSummary({ appointment, lookups }: { appointment: Appointment; lookups: Lookups }) {
  const order = appointment.order_id ? lookups.orders.get(appointment.order_id) : undefined;
  const type = lookups.types.find((item) => item.id === appointment.type_id);
  const user = resourceName(lookups.resources, appointment.resource_id);
  return (
    <div>
      <div className="cc-cal-info-head">
        <div>
          <div className="cc-cal-info-title">{patientOf(appointment, lookups.patients)}</div>
          <div className="cc-route-muted">{MODE[appointment.mode] ?? appointment.mode}</div>
        </div>
        <span style={{ marginLeft: "auto" }}>
          <StatusChip status={appointment.status} label={APPOINTMENT_STATUS[appointment.status]} />
        </span>
      </div>
      <div className="cc-cal-info-boxes">
        <div className="cc-cal-info-box">
          <div className="cc-cal-key">TIME</div>
          <div>
            {dateText(appointment.local_starts)} {timeText(appointment.local_starts)} - {timeText(appointment.local_ends)}{" "}
            {appointment.time_zone}
          </div>
        </div>
        <div className="cc-cal-info-box">
          <div className="cc-cal-key">USER</div>
          <div>{user || "Not assigned"}</div>
        </div>
      </div>
      <dl className="cc-cal-facts">
        <dt>Order# :</dt>
        <dd>{appointment.order_id ? <Link to={orderPath(appointment.order_id)}>{orderLabel(appointment, lookups.orders)}</Link> : "--"}</dd>
        <dt>Order Type:</dt>
        <dd>{order?.order_type ? order.order_type.replace(/_/g, " ") : "--"}</dd>
        <dt>Appt. Booking Type:</dt>
        <dd>{type?.name ?? "--"}</dd>
        <dt>Branch:</dt>
        <dd>{lookups.branchName(appointment.branch_id) || "--"}</dd>
        {appointment.address ? (
          <>
            <dt>Address:</dt>
            <dd>{appointment.address}</dd>
          </>
        ) : null}
        {appointment.purpose ? (
          <>
            <dt>Note:</dt>
            <dd>{appointment.purpose}</dd>
          </>
        ) : null}
      </dl>
    </div>
  );
}

function useAfterSave() {
  const client = useQueryClient();
  return () => client.invalidateQueries({ queryKey: ["classic", "calendar"] });
}

function SaveButtons({ busy, label, onSave, onClose, danger }: { busy: boolean; label: string; onSave: () => void; onClose: () => void; danger?: boolean }) {
  return (
    <>
      <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
        Close
      </button>
      <button type="button" className={danger ? "cc-btn cc-btn-warn" : "cc-btn"} disabled={busy} onClick={onSave}>
        {label}
      </button>
    </>
  );
}

function appointmentOptions(appointments: Appointment[], lookups: Pick<Lookups, "orders" | "patients">) {
  return appointments.map((item) => ({
    value: item.id,
    label: [orderLabel(item, lookups.orders), patientOf(item, lookups.patients), `${dateText(item.local_starts)} ${timeText(item.local_starts)}`]
      .filter(Boolean)
      .join(" - "),
  }));
}

/** "Cancel Order Appointment": Order, Cancel Reason, Notes. */
export function CancelAppointmentDialog({
  appointments,
  lookups,
  onClose,
}: {
  appointments: Appointment[];
  lookups: Pick<Lookups, "orders" | "patients">;
  onClose: (done: boolean) => void;
}) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const after = useAfterSave();
  const [chosen, setChosen] = useState(appointments.length === 1 ? appointments[0]!.id : "");
  const [cancelReason, setCancelReason] = useState("");
  const [notes, setNotes] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const reasons = useListOptions("scheduling", "cancel_reason");
  const reasonLabel = reasons.find((item) => item.value === cancelReason)?.label ?? "";

  const save = async () => {
    const next: Record<string, string> = {};
    if (!chosen) next.order = "Order is required.";
    if (!notes.trim()) next.notes = "Notes are required.";
    setErrors(next);
    if (Object.keys(next).length) return;
    setBusy(true);
    try {
      await moveAppointment(tenant.id, chosen, "cancelled", withReason(reasonLabel, notes));
      toast.success("Appointment cancelled successfully.");
      await after();
      onClose(true);
    } catch (error) {
      toast.error(messageOf(error));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      title="Cancel Order Appointment"
      onClose={() => onClose(false)}
      width={560}
      actions={<SaveButtons busy={busy} label="Save" onSave={() => void save()} onClose={() => onClose(false)} danger />}
    >
      <SelectField
        label="Order"
        required
        placeholder="Select"
        options={appointmentOptions(appointments, lookups)}
        value={chosen}
        onChange={(event) => setChosen(event.target.value)}
        error={errors.order}
      />
      <SelectField label="Cancel Reason" options={reasons} placeholder="Select" value={cancelReason} onChange={(event) => setCancelReason(event.target.value)} />
      <TextArea label="Notes" required value={notes} onChange={(event) => setNotes(event.target.value)} error={errors.notes} maxLength={500} />
    </Dialog>
  );
}

/** Patient No Show: the old confirmation, with the reason the API keeps. */
export function NoShowDialog({ appointment, onClose }: { appointment: Appointment; onClose: (done: boolean) => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const after = useAfterSave();
  const [reason, setReason] = useState("Patient did not show up.");
  const [busy, setBusy] = useState(false);
  const save = async () => {
    if (!reason.trim()) return;
    setBusy(true);
    try {
      await moveAppointment(tenant.id, appointment.id, "no_show", reason.trim());
      toast.success("Appointment marked as patient no show.");
      await after();
      onClose(true);
    } catch (error) {
      toast.error(messageOf(error));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      title="Confirmation"
      onClose={() => onClose(false)}
      width={460}
      actions={<SaveButtons busy={busy || !reason.trim()} label="Yes" onSave={() => void save()} onClose={() => onClose(false)} />}
    >
      <p style={{ marginTop: 0 }}>Are you sure you want to mark this appointment as patient no show?</p>
      <TextField label="Reason" required value={reason} onChange={(event) => setReason(event.target.value)} maxLength={500} />
    </Dialog>
  );
}

/** Reassign User: who could take it (the API's suggestions) and the person chosen. */
export function ReassignDialog({
  appointment,
  resources,
  onClose,
}: {
  appointment: Appointment;
  resources: Resource[];
  onClose: (done: boolean) => void;
}) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const after = useAfterSave();
  const suggestions = useQuery({
    queryKey: ["classic", "calendar", "suggestions", tenant.id, appointment.id],
    retry: false,
    queryFn: () => fetchSuggestions(tenant.id, appointment.id),
  });
  const [user, setUser] = useState("");
  const [reason, setReason] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const options = (suggestions.data?.length
    ? suggestions.data.map((item) => ({ value: item.resource_id, label: `${item.name} (score ${item.score})` }))
    : resources.filter((item) => item.active && item.id !== appointment.resource_id).map((item) => ({ value: item.id, label: item.name })));

  const save = async () => {
    const next: Record<string, string> = {};
    if (!user) next.user = "User is required.";
    if (!reason.trim()) next.reason = "Reason is required.";
    setErrors(next);
    if (Object.keys(next).length) return;
    setBusy(true);
    try {
      await reassignAppointment(tenant.id, appointment.id, user, reason.trim());
      toast.success("User reassigned successfully.");
      await after();
      onClose(true);
    } catch (error) {
      toast.error(messageOf(error));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      title="Reassign User"
      onClose={() => onClose(false)}
      width={560}
      actions={<SaveButtons busy={busy} label="Save" onSave={() => void save()} onClose={() => onClose(false)} />}
    >
      <TextField label="Current User" value={resourceName(resources, appointment.resource_id) || "Not assigned"} disabled />
      <SelectField
        label="User"
        required
        placeholder="Select"
        options={options}
        value={user}
        onChange={(event) => setUser(event.target.value)}
        error={errors.user}
        hint={suggestions.isPending ? "Finding who could take it..." : undefined}
      />
      {suggestions.data?.find((item) => item.resource_id === user)?.reasons.length ? (
        <ul className="cc-route-muted">
          {suggestions.data.find((item) => item.resource_id === user)!.reasons.map((text) => (
            <li key={text}>{text}</li>
          ))}
        </ul>
      ) : null}
      <TextArea label="Reason" required value={reason} onChange={(event) => setReason(event.target.value)} error={errors.reason} maxLength={500} />
    </Dialog>
  );
}

/**
 * Reschedule (the old route-queue appointment dialog): Order, Route Date, Preferred Start
 * Time, End Time, Preferred Technician, Patient Timezone. The new time is booked first and
 * the old appointment becomes rescheduled.
 */
export function RescheduleDialog({
  title = "Reschedule Appointment",
  appointments,
  lookups,
  onClose,
}: {
  title?: string;
  appointments: Appointment[];
  lookups: Pick<Lookups, "orders" | "patients" | "resources">;
  onClose: (done: boolean) => void;
}) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const after = useAfterSave();
  const first = appointments.length === 1 ? appointments[0]! : null;
  const [chosen, setChosen] = useState(first?.id ?? "");
  const current = appointments.find((item) => item.id === chosen) ?? null;
  const [day, setDay] = useState(first ? first.local_starts.slice(0, 10) : todayIso());
  const [time, setTime] = useState(first ? first.local_starts.slice(11, 16) : "09:00");
  const [tech, setTech] = useState(first?.resource_id ?? "");
  const [reason, setReason] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const technicians = lookups.resources.filter((item) => item.active);
  const endTime = endOf(current, time);

  const save = async () => {
    const next: Record<string, string> = {};
    if (!current) next.order = "Order is required.";
    if (!day) next.day = "Route Date is required.";
    else if (day < todayIso()) next.day = "Route Date cannot be in the past.";
    if (!time) next.time = "Preferred Start Time is required.";
    if (!reason.trim()) next.reason = "Reason is required.";
    setErrors(next);
    if (Object.keys(next).length || !current) return;
    setBusy(true);
    try {
      await rescheduleAppointment(tenant.id, current.id, zonedToIso(`${day}T${time}`, current.time_zone || undefined), reason.trim(), tech || null);
      toast.success("Appointment rescheduled successfully.");
      await after();
      onClose(true);
    } catch (error) {
      toast.error(messageOf(error));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      title={title}
      onClose={() => onClose(false)}
      width={640}
      actions={<SaveButtons busy={busy} label="Save" onSave={() => void save()} onClose={() => onClose(false)} />}
    >
      <div className="cc-form">
        <SelectField
          label="Order"
          required
          placeholder="Select"
          options={appointmentOptions(appointments, lookups)}
          value={chosen}
          onChange={(event) => {
            setChosen(event.target.value);
            const picked = appointments.find((item) => item.id === event.target.value);
            if (picked) setTech(picked.resource_id ?? "");
          }}
          error={errors.order}
        />
        <DateField label="Route Date" required min={todayIso()} value={day} onChange={(event) => setDay(event.target.value)} error={errors.day} />
        <TextField label="Preferred Start Time" type="time" required value={time} onChange={(event) => setTime(event.target.value)} error={errors.time} />
        <TextField label="End Time" type="time" value={endTime} disabled hint="Kept from the appointment's length." />
        <SelectField
          label="Preferred Technician"
          placeholder="Anyone free"
          options={technicians.map((item) => ({ value: item.id, label: item.name }))}
          value={tech}
          onChange={(event) => setTech(event.target.value)}
        />
        <TextField label="Patient Timezone" value={current?.time_zone ?? ""} disabled />
      </div>
      <TextArea label="Reason" required value={reason} onChange={(event) => setReason(event.target.value)} error={errors.reason} maxLength={500} />
    </Dialog>
  );
}

/** The new end time ("HH:MM"): the start plus the appointment's own length, which a
 *  reschedule keeps. */
export function endOf(appointment: Appointment | null, start: string): string {
  if (!appointment || !/^\d{2}:\d{2}$/.test(start)) return "";
  const minutes = Math.round((Date.parse(appointment.ends_at) - Date.parse(appointment.starts_at)) / 60_000);
  if (!Number.isFinite(minutes) || minutes <= 0) return "";
  const [h, m] = start.split(":").map(Number);
  const total = (h! * 60 + m! + minutes) % (24 * 60);
  return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
}

export type AppointmentAction = "noShow" | "reassign" | "reschedule" | "cancel";

/** The four buttons under an open appointment, for people who may book. */
export function AppointmentActions({ appointment, onAction, extra }: { appointment: Appointment; onAction: (action: AppointmentAction) => void; extra?: ReactNode }) {
  const open = OPEN_STATUSES.includes(appointment.status);
  return (
    <div className="cc-cal-actions">
      {extra}
      {open ? (
        <>
          <button type="button" className="cc-btn cc-btn-accent" onClick={() => onAction("noShow")}>
            Patient No Show
          </button>
          <button type="button" className="cc-btn cc-btn-accent" onClick={() => onAction("reassign")}>
            Reassign User
          </button>
          <button type="button" className="cc-btn cc-btn-accent" onClick={() => onAction("reschedule")}>
            Reschedule Appt.
          </button>
          <button type="button" className="cc-btn cc-btn-warn" onClick={() => onAction("cancel")}>
            Cancel Appt.
          </button>
        </>
      ) : null}
    </div>
  );
}

/** Opens the dialog for an action on one appointment. */
export function ActionDialog({
  action,
  appointment,
  lookups,
  onClose,
}: {
  action: AppointmentAction;
  appointment: Appointment;
  lookups: Lookups;
  onClose: (done: boolean) => void;
}) {
  if (action === "noShow") return <NoShowDialog appointment={appointment} onClose={onClose} />;
  if (action === "reassign") return <ReassignDialog appointment={appointment} resources={lookups.resources} onClose={onClose} />;
  if (action === "reschedule") return <RescheduleDialog appointments={[appointment]} lookups={lookups} onClose={onClose} />;
  return <CancelAppointmentDialog appointments={[appointment]} lookups={lookups} onClose={onClose} />;
}

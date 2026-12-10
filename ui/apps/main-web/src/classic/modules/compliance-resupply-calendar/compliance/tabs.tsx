import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import {
  addUsage,
  CHECK_RESULT,
  countingMinutes,
  daysOf,
  evaluate,
  fetchChecks,
  fetchDeviceHistory,
  fetchUsage,
  fetchWindows,
  minutesText,
  type Device,
  type DeviceMove,
  type Evaluation,
  type UsageRow,
} from "../../../../features/compliance/api";
import { fetchPosts, fetchRecordChannels, inviteGuest, joinChannel, openPatientChat, writePost } from "../../../../features/chat/api";
import type { Contact } from "../../../../features/contacts/api";
import { MESSAGE_STATUS, fetchMessages } from "../../../../features/messaging/api";
import { fetchOrder, type Order } from "../../../../features/orders/api";
import { APPOINTMENT_STATUS, fetchAppointments, fetchResources, MODE, type Appointment } from "../../../../features/scheduling/api";
import { correctNote, fetchNotes, type WorkNote } from "../../../../features/workqueue/api";
import { addComment, fetchComments } from "../../../../features/workqueue/organizeApi";
import { messageOf } from "../../../../lib/api";
import {
  Card,
  DataGrid,
  DateField,
  Dialog,
  LoadState,
  TextArea,
  TextField,
  useClassicAccess,
  useClassicToast,
  type GridColumn,
} from "../../../components";
import { FooterButtons, useRefreshCompliance } from "./actions";
import { addDaysIso, closePatientNote, fmtDate, fmtDateTime, NOTE_RECORD, STATUS_LABEL, todayIso, useNoteLists, usePeopleNames } from "./data";
import { orderPath } from "./rows";

/** What every tab of the patient compliance view is given. */
export interface TabProps {
  device: Device;
  contact?: Contact;
  order?: Order;
  bucketId: string;
  /** Where the Notes tab's add page is. */
  addNotePath: string;
}

const words = (text: string) => text.replace(/_/g, " ").replace(/^\w/, (first) => first.toUpperCase());

/* ---------- Report ---------- */

/** One bar a day: its height the minutes of use; a day with no data a short grey mark; the
 *  dashed line the minutes that make a day count. */
function UsageStrip({ days, minimum }: { days: { day: string; minutes: number | null }[]; minimum: number | null }) {
  if (!days.length) return null;
  const height = 64;
  const step = 7;
  const width = days.length * step;
  const most = Math.max(60, minimum ? Math.round(minimum * 1.5) : 0, ...days.map((entry) => entry.minutes ?? 0));
  const y = (minutes: number) => height - Math.round((Math.min(minutes, most) / most) * (height - 4));
  const known = days.filter((entry) => entry.minutes !== null).length;
  return (
    <svg className="ccm-usage-strip" role="img" aria-label={`Daily usage: ${known} of ${days.length} days with data`} viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none">
      {days.map((entry, index) =>
        entry.minutes === null ? (
          <rect key={entry.day} x={index * step + 1} y={height - 3} width={step - 2} height={2} fill="#c3cedf">
            <title>{`${fmtDate(entry.day)}: no data`}</title>
          </rect>
        ) : (
          <rect
            key={entry.day}
            x={index * step + 1}
            y={y(entry.minutes)}
            width={step - 2}
            height={height - y(entry.minutes)}
            fill={minimum !== null && entry.minutes < minimum ? "#f44336" : "#29a746"}
          >
            <title>{`${fmtDate(entry.day)}: ${minutesText(entry.minutes)}`}</title>
          </rect>
        ),
      )}
      {minimum !== null ? <line x1={0} x2={width} y1={y(minimum)} y2={y(minimum)} stroke="#004891" strokeWidth={1} strokeDasharray="4 3" /> : null}
    </svg>
  );
}

function AddUsageDialog({ device, onClose }: { device: Device; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshCompliance();
  const yesterday = addDaysIso(todayIso(), -1);
  const [lines, setLines] = useState<{ day: string; minutes: string }[]>([{ day: yesterday, minutes: "" }]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const set = (index: number, patch: Partial<{ day: string; minutes: string }>) => setLines(lines.map((line, at) => (at === index ? { ...line, ...patch } : line)));
  const save = async () => {
    const days = lines.filter((line) => line.day && line.minutes !== "").map((line) => ({ day: line.day, minutes: Number(line.minutes) }));
    if (!days.length) return setError("Enter at least one day with its minutes.");
    if (days.some((line) => !Number.isInteger(line.minutes) || line.minutes < 0 || line.minutes > 1440)) return setError("Minutes are 0 to 1440 a day.");
    if (days.some((line) => line.day < device.setup_on || line.day > yesterday)) return setError(`Days are from the setup date (${fmtDate(device.setup_on)}) up to yesterday.`);
    setError("");
    setBusy(true);
    try {
      await addUsage(tenant.id, device.id, days);
      toast.success("Usage saved successfully.");
      await refresh();
      onClose();
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      title="Add Usage"
      width={560}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setLines([...lines, { day: addDaysIso(lines[lines.length - 1]?.day || yesterday, -1), minutes: "" }])}>
            Add Day
          </button>
          <button type="button" className="cc-btn ccm-green" disabled={busy} onClick={() => void save()}>
            Save
          </button>
        </>
      }
    >
      {lines.map((line, index) => (
        <div key={index} className="cc-form">
          <DateField label="Usage Date" required min={device.setup_on} max={yesterday} value={line.day} onChange={(event) => set(index, { day: event.target.value })} />
          <TextField label="Minutes" required type="number" min={0} max={1440} value={line.minutes} onChange={(event) => set(index, { minutes: event.target.value })} />
          {lines.length > 1 ? (
            <button type="button" className="cc-btn cc-btn-stroked" style={{ alignSelf: "end" }} onClick={() => setLines(lines.filter((_, at) => at !== index))}>
              Remove
            </button>
          ) : null}
        </div>
      ))}
      {error ? (
        <p className="cc-field-error" role="alert">
          {error}
        </p>
      ) : null}
    </Dialog>
  );
}

const RESULT: Record<string, string> = { ...STATUS_LABEL, undecided: "Not decided" };

/** The old Report tab showed the maker's compliance report. The new API keeps the daily
 *  usage, the evaluations and the status history, so those are the report here. */
export function ReportTab({ device, order, bucketId }: TabProps) {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const toast = useClassicToast();
  const refresh = useRefreshCompliance();
  const people = usePeopleNames();
  const today = todayIso();
  const earliest = [device.setup_on, addDaysIso(today, -89)].sort().pop() ?? device.setup_on;
  const [from, setFrom] = useState(earliest);
  const [to, setTo] = useState(today);
  const [adding, setAdding] = useState(false);
  const [busy, setBusy] = useState(false);
  const usage = useQuery({ queryKey: ["classic", "compliance", "usage", tenant.id, device.id, from, to], retry: false, queryFn: () => fetchUsage(tenant.id, device.id, from, to) });
  const windows = useQuery({ queryKey: ["classic", "compliance", "windows", tenant.id, device.id], retry: false, queryFn: () => fetchWindows(tenant.id, device.id) });
  const history = useQuery({ queryKey: ["classic", "compliance", "history", tenant.id, device.id], retry: false, queryFn: () => fetchDeviceHistory(tenant.id, device.id) });
  const minimum = countingMinutes(windows.data ?? []);
  const live = device.status !== "ended";
  const canChange = access.canWrite("compliance.change") && live;

  const evaluateNow = async () => {
    setBusy(true);
    try {
      await evaluate(tenant.id, device.id);
      toast.success("Compliance evaluated successfully.");
      await refresh();
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  const usageColumns: GridColumn<UsageRow>[] = [
    { id: "day", header: "Date", value: (row) => row.day, cell: (row) => fmtDate(row.day) },
    { id: "use", header: "Usage", value: (row) => row.minutes, cell: (row) => minutesText(row.minutes), align: "right" },
    { id: "minutes", header: "Minutes", align: "right" },
    { id: "counts", header: "Counts", value: (row) => (minimum === null ? "" : row.minutes >= minimum ? "Yes" : "No") },
    { id: "source", header: "Source", value: (row) => words(row.source) },
    { id: "received_at", header: "Received", value: (row) => row.received_at, cell: (row) => fmtDateTime(row.received_at) },
  ];
  const windowColumns: GridColumn<Evaluation>[] = [
    { id: "evaluated_at", header: "Evaluated", cell: (row) => fmtDateTime(row.evaluated_at) },
    { id: "result", header: "Result", value: (row) => RESULT[row.result] ?? words(row.result) },
    { id: "window", header: "Window", value: (row) => `${fmtDate(row.window_start)} - ${fmtDate(row.window_end)}` },
    { id: "days_required", header: "Days Required", align: "right" },
    { id: "days_met", header: "Days Met", align: "right" },
    { id: "rule_version", header: "Rule Version", align: "right", value: (row) => (row.rule_set_id ? row.rule_version : "") },
  ];
  const historyColumns: GridColumn<DeviceMove>[] = [
    { id: "at", header: "Date", value: (row) => row.at, cell: (row) => fmtDateTime(row.at) },
    { id: "from_status", header: "From", value: (row) => (row.from_status ? (STATUS_LABEL[row.from_status] ?? row.from_status) : "") },
    { id: "to_status", header: "To", value: (row) => STATUS_LABEL[row.to_status] ?? row.to_status },
    { id: "reason", header: "Reason" },
    { id: "by_user", header: "By", value: (row) => people.name(row.by_user) || words(row.origin) },
  ];

  return (
    <div>
      {canChange ? (
        <div className="ccm-footer-buttons" style={{ justifyContent: "flex-start", paddingTop: 0 }}>
          <button type="button" className="cc-btn" disabled={busy} onClick={() => void evaluateNow()}>
            Evaluate Now
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setAdding(true)}>
            Add Usage
          </button>
        </div>
      ) : null}
      <Card
        title="Daily Usage"
        actions={
          <span className="cc-form" style={{ display: "inline-flex", gap: 8, margin: 0 }}>
            <DateField label="From" min={device.setup_on} max={to} value={from} onChange={(event) => event.target.value && setFrom(event.target.value)} />
            <DateField label="To" min={from} value={to} onChange={(event) => event.target.value && setTo(event.target.value)} />
          </span>
        }
      >
        <p className="ccm-note-line">
          {minimum === null ? "No evaluation yet, so no day is marked as counting." : `A day counts at ${minutesText(minimum)} or more.`}
        </p>
        <LoadState loading={usage.isPending} error={usage.error} onRetry={() => void usage.refetch()}>
          <UsageStrip days={daysOf(from, to, usage.data ?? [])} minimum={minimum} />
          <DataGrid
            label="Daily usage"
            columns={usageColumns}
            rows={[...(usage.data ?? [])].sort((a, b) => b.day.localeCompare(a.day))}
            rowKey={(row) => row.day}
            defaultPageSize={10}
            exportName="daily-usage"
          />
        </LoadState>
      </Card>
      <div style={{ height: 8 }} />
      <Card title="Compliance Windows">
        <LoadState loading={windows.isPending} error={windows.error} onRetry={() => void windows.refetch()}>
          <DataGrid label="Compliance windows" columns={windowColumns} rows={windows.data ?? []} rowKey={(row) => row.id} defaultPageSize={10} emptyText="No evaluation kept yet." />
        </LoadState>
      </Card>
      <div style={{ height: 8 }} />
      <Card title="Status History">
        <LoadState loading={history.isPending} error={history.error} onRetry={() => void history.refetch()}>
          <DataGrid label="Status history" columns={historyColumns} rows={history.data ?? []} rowKey={(row) => `${row.at}-${row.to_status}`} defaultPageSize={10} />
        </LoadState>
      </Card>
      <FooterButtons device={device} order={order} bucketId={bucketId} report period={{ from, to }} />
      {adding ? <AddUsageDialog device={device} onClose={() => setAdding(false)} /> : null}
    </div>
  );
}

/* ---------- Notes ---------- */

/** The old "Add Comment" on a note: the comments so far and a new one. */
function CommentDialog({ note, onClose }: { note: WorkNote; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const people = usePeopleNames();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const comments = useQuery({ queryKey: ["classic", "compliance", "comments", tenant.id, note.id], retry: false, queryFn: () => fetchComments(tenant.id, note.id) });
  const save = async () => {
    if (!text.trim()) return;
    setBusy(true);
    try {
      await addComment(tenant.id, note.id, text.trim());
      toast.success("Comment added successfully.");
      setText("");
      await comments.refetch();
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      title="Add Comment"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Close
          </button>
          <button type="button" className="cc-btn ccm-green" disabled={busy || !text.trim()} onClick={() => void save()}>
            Save
          </button>
        </>
      }
    >
      <LoadState loading={comments.isPending} error={comments.error} onRetry={() => void comments.refetch()}>
        {comments.data?.length ? (
          <ul className="ccm-timeline" aria-label="Comments">
            {comments.data.map((comment) => (
              <li key={comment.id}>
                <small>
                  {people.name(comment.created_by)} · {fmtDateTime(comment.created_at)}
                </small>
                <div style={{ whiteSpace: "pre-wrap" }}>{comment.text}</div>
              </li>
            ))}
          </ul>
        ) : (
          <p className="ccm-note-line">No comments yet.</p>
        )}
      </LoadState>
      <TextArea label="Comment" required rows={3} maxLength={2000} value={text} onChange={(event) => setText(event.target.value)} />
    </Dialog>
  );
}

function NoteCard({ note, open }: { note: WorkNote; open: boolean }) {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const toast = useClassicToast();
  const refresh = useRefreshCompliance();
  const lists = useNoteLists();
  const people = usePeopleNames();
  const [editing, setEditing] = useState(false);
  const [commenting, setCommenting] = useState(false);
  const [text, setText] = useState(note.text);
  const [busy, setBusy] = useState(false);
  const canChange = access.canWrite("workqueue.change");
  const run = async (call: () => Promise<unknown>, done: string) => {
    setBusy(true);
    try {
      await call();
      toast.success(done);
      setEditing(false);
      await refresh();
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };
  return (
    <article className="ccm-note" aria-label={`Note by ${people.name(note.created_by) || note.created_by}`}>
      <div className="ccm-note-head">
        <strong className="ccm-note-type">{note.kind ? lists.label("note_type", note.kind) : "Note"}</strong>
        <span>
          ( Created By: <strong>{people.name(note.created_by) || words(note.source || "")}</strong>
        </span>
        <span>
          On: <strong>{fmtDateTime(note.created_at)}</strong>
        </span>
        <span>
          Assigned To: <strong>{people.name(note.assigned_to)}</strong> )
        </span>
        {note.severity ? <span>Severity: {lists.label("note_severity", note.severity)}</span> : null}
        {note.needed_by ? <span>Date Needed: {fmtDate(note.needed_by)}</span> : null}
        <span className="ccm-note-tag">Patient Note</span>
        <span className="ccm-note-tools">
          {canChange ? (
            <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setEditing(!editing)}>
              {editing ? "Close Edit Note" : "Edit"}
            </button>
          ) : null}
          {canChange && open ? (
            <button type="button" className="cc-btn cc-btn-stroked" disabled={busy} onClick={() => void run(() => closePatientNote(tenant.id, note.id), "Note closed successfully.")}>
              Close Note
            </button>
          ) : null}
          {canChange ? (
            <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setCommenting(true)}>
              Add Comment
            </button>
          ) : null}
        </span>
      </div>
      {commenting ? <CommentDialog note={note} onClose={() => setCommenting(false)} /> : null}
      {editing ? (
        <div style={{ padding: 8 }}>
          <TextArea label="Note Description" rows={4} value={text} onChange={(event) => setText(event.target.value)} />
          <div className="ccm-footer-buttons">
            <button type="button" className="cc-btn ccm-green" disabled={busy || !text.trim()} onClick={() => void run(() => correctNote(tenant.id, note.id, text.trim()), "Note updated successfully.")}>
              Update
            </button>
          </div>
        </div>
      ) : (
        <div className="ccm-note-body">{note.text}</div>
      )}
    </article>
  );
}

export function NotesTab({ device, order, bucketId, addNotePath }: TabProps) {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const notes = useQuery({
    queryKey: ["classic", "compliance", "notes", tenant.id, device.contact_id],
    retry: false,
    queryFn: () => fetchNotes(tenant.id, { record_type: NOTE_RECORD, record_id: device.contact_id, limit: 200 }),
  });
  const rows = notes.data?.rows ?? [];
  const open = rows.filter((note) => note.state !== "closed");
  const closed = rows.filter((note) => note.state === "closed");
  return (
    <div className="ccm-notes">
      {access.canWrite("workqueue.change") ? (
        <div className="ccm-footer-buttons" style={{ justifyContent: "flex-start", paddingTop: 0 }}>
          <Link className="cc-btn" to={addNotePath}>
            Add Notes
          </Link>
        </div>
      ) : null}
      <LoadState loading={notes.isPending} error={notes.error} onRetry={() => void notes.refetch()}>
        {open.length ? (
          <details open>
            <summary>Open Notes</summary>
            {open.map((note) => (
              <NoteCard key={note.id} note={note} open />
            ))}
          </details>
        ) : null}
        {closed.length ? (
          <details open={!open.length}>
            <summary>Close Notes</summary>
            {closed.map((note) => (
              <NoteCard key={note.id} note={note} open={false} />
            ))}
          </details>
        ) : null}
        {!rows.length ? <div className="ccm-empty">No records found.</div> : null}
      </LoadState>
      <FooterButtons device={device} order={order} bucketId={bucketId} />
    </div>
  );
}

/* ---------- Communication Log ---------- */

export function CommunicationLogTab({ device }: TabProps) {
  const { tenant } = useWorkspace();
  const messages = useQuery({
    queryKey: ["classic", "compliance", "messages", tenant.id, device.contact_id],
    retry: false,
    queryFn: () => fetchMessages(tenant.id, { contact_id: device.contact_id, limit: 100 }),
  });
  return (
    <LoadState loading={messages.isPending} error={messages.error} onRetry={() => void messages.refetch()}>
      {messages.data?.rows.length ? (
        <ul className="ccm-timeline" aria-label="Communication Log">
          {messages.data.rows.map((message) => (
            <li key={message.id} data-in={message.direction === "inbound"}>
              <strong>
                {words(message.channel)} {message.direction === "inbound" ? "received" : "sent"}
              </strong>{" "}
              · {MESSAGE_STATUS[message.status] ?? words(message.status)}
              <small>{fmtDateTime(message.sent_at ?? message.created_at)}</small>
              <div style={{ whiteSpace: "pre-wrap" }}>{message.body}</div>
            </li>
          ))}
        </ul>
      ) : (
        <div className="ccm-empty">No communication found.</div>
      )}
    </LoadState>
  );
}

/* ---------- Future Order ---------- */

interface FutureOrder {
  id: string;
  order?: Order;
  /** Why compliance made it: met, or a long-term check. */
  why: string;
}

/** The orders compliance made for the device (when its pattern was met, and after each
 *  long-term check that kept up), and the next long-term check, when orders follow it. */
export function FutureOrderTab({ device }: TabProps) {
  const { tenant } = useWorkspace();
  const checks = useQuery({ queryKey: ["classic", "compliance", "checks", tenant.id, device.id], retry: false, queryFn: () => fetchChecks(tenant.id, device.id) });
  const made = [
    ...(device.met_order_id ? [{ id: device.met_order_id, why: "Compliance met" }] : []),
    ...(checks.data ?? []).filter((check) => check.order_id).map((check) => ({ id: check.order_id!, why: `Long-term check: ${CHECK_RESULT[check.result] ?? check.result}` })),
  ];
  const ids = made.map((row) => row.id);
  const orders = useQuery({
    queryKey: ["classic", "compliance", "future-orders", tenant.id, ids],
    enabled: ids.length > 0,
    retry: false,
    queryFn: async () => new Map((await Promise.all(ids.map((id) => fetchOrder(tenant.id, id).catch(() => null)))).filter((order): order is Order => order !== null).map((order) => [order.id, order])),
  });
  const rows: FutureOrder[] = made.map((row) => ({ ...row, order: orders.data?.get(row.id) }));
  const columns: GridColumn<FutureOrder>[] = [
    { id: "status", header: "Status", value: (row) => (row.order ? words(row.order.status) : "") },
    { id: "orderType", header: "Order Type", value: (row) => row.order?.order_type ?? "" },
    { id: "workflow", header: "Workflow Status", value: (row) => row.why },
    { id: "number", header: "Order #", value: (row) => row.order?.number ?? "" },
    { id: "setup", header: "Compliance Setup Date", value: () => fmtDate(device.setup_on) },
    { id: "next", header: "Next Order Date", value: () => fmtDate(device.next_check_on) },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) => <Link to={orderPath(row.id)}>Open</Link>,
    },
  ];
  return (
    <div className="cc-card" style={{ padding: 12 }}>
      {device.next_check_on ? <p className="ccm-note-line">Next long-term check: {fmtDate(device.next_check_on)}</p> : null}
      <LoadState loading={checks.isPending} error={checks.error} onRetry={() => void checks.refetch()}>
        <DataGrid label="Future orders" columns={columns} rows={rows} rowKey={(row) => row.id} emptyText="No orders made from compliance yet." />
      </LoadState>
    </div>
  );
}

/* ---------- Appointment History ---------- */

export function AppointmentHistoryTab({ device, order }: TabProps) {
  const { tenant } = useWorkspace();
  const people = usePeopleNames();
  const appointments = useQuery({
    queryKey: ["classic", "compliance", "appointments", tenant.id, device.order_id],
    retry: false,
    queryFn: () => fetchAppointments(tenant.id, { order_id: device.order_id, limit: 100 }),
  });
  const resources = useQuery({
    queryKey: ["classic", "compliance", "resources", tenant.id],
    retry: false,
    staleTime: 5 * 60_000,
    queryFn: async () => {
      try {
        return new Map((await fetchResources(tenant.id, { include_inactive: true, limit: 200 })).rows.map((resource) => [resource.id, resource.name]));
      } catch {
        return new Map<string, string>();
      }
    },
  });
  const columns: GridColumn<Appointment>[] = [
    { id: "starts_at", header: "Date & Time", value: (row) => row.starts_at, cell: (row) => `${fmtDateTime(row.starts_at)} - ${fmtDateTime(row.ends_at).slice(11)}` },
    { id: "mode", header: "Appt Request Type", value: (row) => MODE[row.mode] ?? words(row.mode) },
    { id: "resource_id", header: "Resource", value: (row) => (row.resource_id ? (resources.data?.get(row.resource_id) ?? "") : "") },
    { id: "booked_by", header: "Schedule By", value: (row) => people.name(row.booked_by) || words(row.booked_origin) },
    { id: "status", header: "Appointment Status", value: (row) => APPOINTMENT_STATUS[row.status] ?? words(row.status) },
    {
      id: "actions",
      header: "Actions",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) => <Link to={`/classic/calendar/appointment/${row.id}`}>Open</Link>,
    },
  ];
  return (
    <div className="cc-card" style={{ padding: 12 }}>
      {order ? (
        <p className="ccm-note-line">
          Order <Link to={orderPath(order.id)}>{order.number}</Link>
        </p>
      ) : null}
      <LoadState loading={appointments.isPending} error={appointments.error} onRetry={() => void appointments.refetch()}>
        <DataGrid label="Appointment history" columns={columns} rows={appointments.data?.rows ?? []} rowKey={(row) => row.id} defaultPageSize={10} />
      </LoadState>
    </div>
  );
}

/* ---------- My Team / External ---------- */

/** The old "My Team" and "External" tabs: the patient's team conversation and the one with
 *  outside people (invited by email, with `chat.outside`). There is one of each per patient,
 *  the same one the patient dashboard and the chat screens open. */
export function ChatGroupTab({ device, audience }: TabProps & { audience: "team" | "external" }) {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const toast = useClassicToast();
  const label = audience === "team" ? "My Team" : "External";
  const [text, setText] = useState("");
  const [guest, setGuest] = useState({ name: "", email: "" });
  const [busy, setBusy] = useState(false);
  const channels = useQuery({
    queryKey: ["classic", "compliance", "chat", tenant.id, device.contact_id],
    retry: false,
    queryFn: () => fetchRecordChannels(tenant.id, "contact", device.contact_id),
  });
  const channel = (channels.data ?? []).find((item) => item.audience === audience && !item.archived);
  const posts = useQuery({
    queryKey: ["classic", "compliance", "chat-posts", tenant.id, channel?.id],
    enabled: Boolean(channel?.member),
    retry: false,
    queryFn: () => fetchPosts(tenant.id, channel!.id),
  });
  const canWrite = access.canWrite("chat.use");
  const run = async (call: () => Promise<unknown>, done: string) => {
    setBusy(true);
    try {
      await call();
      if (done) toast.success(done);
      await channels.refetch();
      await posts.refetch();
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };
  const start = () => run(() => openPatientChat(tenant.id, device.contact_id, audience), "Conversation started.");
  const send = () =>
    run(async () => {
      if (!channel) return;
      if (!channel.member) await joinChannel(tenant.id, channel.id);
      await writePost(tenant.id, channel.id, { body: text.trim(), mentions: [], everyone: false });
      setText("");
    }, "");
  return (
    <div className="cc-card" style={{ padding: 12 }}>
      <LoadState loading={channels.isPending} error={channels.error} onRetry={() => void channels.refetch()}>
        {!channel ? (
          <div className="ccm-empty">
            <p>You are not in the {label} conversation about this patient yet.</p>
            {canWrite ? (
              <button type="button" className="cc-btn" disabled={busy} onClick={() => void start()}>
                Open {label} Conversation
              </button>
            ) : null}
          </div>
        ) : (
          <>
            <p className="ccm-note-line">
              <strong>{label}</strong>
            </p>
            {channel.member ? (
              <LoadState loading={posts.isPending} error={posts.error} onRetry={() => void posts.refetch()}>
                {posts.data?.posts.length ? (
                  <ul className="ccm-timeline" aria-label={`${label} conversation`}>
                    {[...posts.data.posts].reverse().map((post) => (
                      <li key={post.id} data-in={!post.mine}>
                        <small>
                          {post.author_name} · {fmtDateTime(post.created_at)}
                        </small>
                        <div style={{ whiteSpace: "pre-wrap" }}>{post.deleted ? "(deleted)" : post.body}</div>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <div className="ccm-empty">No messages yet.</div>
                )}
              </LoadState>
            ) : (
              <p className="ccm-note-line">You are not in this conversation yet; writing joins it.</p>
            )}
            {canWrite ? (
              <form
                className="ccm-list-tools"
                onSubmit={(event) => {
                  event.preventDefault();
                  if (text.trim()) void send();
                }}
              >
                <input aria-label="Type a message" placeholder="Type a message" value={text} maxLength={4000} onChange={(event) => setText(event.target.value)} />
                <button type="submit" className="cc-btn" disabled={busy || !text.trim()}>
                  Send
                </button>
              </form>
            ) : null}
            {audience === "external" && channel?.admin && access.canWrite("chat.outside") ? (
              <form
                className="cc-form"
                aria-label="Invite outside person"
                onSubmit={(event) => {
                  event.preventDefault();
                  void run(async () => {
                    await inviteGuest(tenant.id, channel.id, guest.name.trim(), guest.email.trim());
                    setGuest({ name: "", email: "" });
                  }, "Invitation sent.");
                }}
              >
                <TextField label="Name" required maxLength={120} value={guest.name} onChange={(event) => setGuest({ ...guest, name: event.target.value })} />
                <TextField label="Email" required type="email" maxLength={254} value={guest.email} onChange={(event) => setGuest({ ...guest, email: event.target.value })} />
                <button type="submit" className="cc-btn cc-btn-stroked" style={{ alignSelf: "end" }} disabled={busy || !guest.name.trim() || !guest.email.trim()}>
                  Invite
                </button>
              </form>
            ) : null}
          </>
        )}
      </LoadState>
    </div>
  );
}

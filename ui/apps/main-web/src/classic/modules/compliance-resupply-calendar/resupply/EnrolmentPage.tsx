import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchContact } from "../../../../features/contacts/api";
import {
  ENROLMENT_STATUS,
  fetchCycles,
  fetchDue,
  fetchEnrolment,
  fetchEnrolmentHistory,
  moveEnrolment,
  setNextDate,
  type Cycle,
  type DueItem,
  type EnrolmentMove,
  type EnrolmentMoveTo,
} from "../../../../features/resupply/api";
import { messageOf } from "../../../../lib/api";
import {
  Card,
  DataGrid,
  DateField,
  Dialog,
  LoadState,
  PatientHeaderCard,
  StatusChip,
  TextArea,
  useClassicAccess,
  useClassicToast,
  type GridColumn,
} from "../../../components";
import {
  addDaysIso,
  branchName,
  dateText,
  dateTimeText,
  managementPath,
  patientName,
  phoneText,
  shortId,
  todayIso,
  useBranches,
  usePeople,
  usePrograms,
  workflowText,
} from "./shared";
import "./resupply.css";

const MOVE_LABEL: Record<EnrolmentMoveTo, string> = { pause: "Pause", resume: "Resume", stop: "Stop" };

/**
 * One patient's resupply enrolment ("Resupply Patient"): the patient, each product's last
 * delivery and next date (Move Date makes it later), Pause / Resume / Stop with a reason,
 * the patient's resupply orders of this enrolment and the enrolment's history. The old
 * product kept this on its resupply subscription; it is reached from a resupply order.
 */
export function EnrolmentPage() {
  const { enrolmentId = "" } = useParams();
  const { tenant } = useWorkspace();
  const client = useQueryClient();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const canChange = access.canWrite("resupply.change");
  const programs = usePrograms();
  const branches = useBranches();
  const people = usePeople();
  const [moving, setMoving] = useState<EnrolmentMoveTo | null>(null);
  const [dateFor, setDateFor] = useState<DueItem | null>(null);
  const [busy, setBusy] = useState(false);

  const key = ["classic", "resupply", "enrolment", tenant.id, enrolmentId];
  const enrolment = useQuery({ queryKey: key, retry: false, queryFn: () => fetchEnrolment(tenant.id, enrolmentId) });
  const due = useQuery({ queryKey: [...key, "due"], retry: false, queryFn: () => fetchDue(tenant.id, enrolmentId) });
  const history = useQuery({ queryKey: [...key, "history"], retry: false, queryFn: () => fetchEnrolmentHistory(tenant.id, enrolmentId) });
  const cycles = useQuery({
    queryKey: [...key, "cycles"],
    retry: false,
    queryFn: () => fetchCycles(tenant.id, { enrolment_id: enrolmentId, limit: 200 }),
  });
  const contactId = enrolment.data?.contact_id ?? "";
  const contact = useQuery({
    queryKey: ["classic", "resupply", "contact", tenant.id, contactId],
    enabled: Boolean(contactId),
    retry: false,
    queryFn: () => fetchContact(tenant.id, contactId),
  });

  const found = enrolment.data;
  const status = found?.status ?? "";
  const moves =
    canChange && found ? (
      <>
        {status === "active" ? (
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setMoving("pause")}>
            Pause
          </button>
        ) : null}
        {status === "paused" ? (
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setMoving("resume")}>
            Resume
          </button>
        ) : null}
        {status !== "stopped" ? (
          <button type="button" className="cc-btn cc-btn-warn" onClick={() => setMoving("stop")}>
            Stop
          </button>
        ) : null}
      </>
    ) : null;

  const run = async (call: () => Promise<unknown>, done: string) => {
    setBusy(true);
    try {
      await call();
      toast.success(done);
      setMoving(null);
      setDateFor(null);
      await client.invalidateQueries({ queryKey: ["classic", "resupply"] });
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  const itemColumns: GridColumn<DueItem>[] = [
    { id: "code", header: "HCPCS" },
    { id: "label", header: "Product" },
    { id: "quantity", header: "Qty" },
    { id: "max_quantity", header: "Max Qty" },
    { id: "every_days", header: "Every (Days)" },
    { id: "last_delivered", header: "Last Delivered", value: (row) => dateText(row.last_delivered) },
    { id: "eligible_on", header: "Eligible On", value: (row) => dateText(row.eligible_on) },
    { id: "due_on", header: "Next Due", value: (row) => dateText(row.due_on) },
    { id: "payer_rule", header: "Payer Rule", value: (row) => (row.payer_rule ? "Yes" : "No") },
  ];
  if (canChange && status !== "stopped") {
    itemColumns.push({
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      cell: (row) =>
        row.due_on ? (
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setDateFor(row)}>
            Move Date
          </button>
        ) : null,
    });
  }

  const cycleColumns: GridColumn<Cycle>[] = [
    {
      id: "id",
      header: "Resupply Order #",
      value: (row) => shortId(row.id),
      cell: (row) => <Link to={managementPath(row.contact_id, row.id)}>{shortId(row.id)}</Link>,
    },
    { id: "due_on", header: "Date Needed", value: (row) => dateText(row.due_on) },
    { id: "status", header: "Workflow Status", value: (row) => workflowText(row.status) },
    { id: "attempts", header: "# of Contacts" },
    { id: "created_at", header: "Created On", value: (row) => dateTimeText(row.created_at) },
  ];

  const historyColumns: GridColumn<EnrolmentMove>[] = [
    { id: "at", header: "Date", value: (row) => dateTimeText(row.at) },
    { id: "from_status", header: "From", value: (row) => (row.from_status ? (ENROLMENT_STATUS[row.from_status] ?? row.from_status) : "") },
    { id: "to_status", header: "To", value: (row) => ENROLMENT_STATUS[row.to_status] ?? row.to_status },
    { id: "reason", header: "Reason" },
    { id: "by_user", header: "By", value: (row) => people.name(row.by_user, row.origin) },
  ];

  return (
    <LoadState loading={enrolment.isPending} error={enrolment.error} onRetry={() => void enrolment.refetch()}>
      {found ? (
        <div>
          <PatientHeaderCard
            name={patientName(contact.data) || "Patient"}
            dateOfBirth={dateText(contact.data?.dob)}
            mobile={phoneText(contact.data?.mobile)}
            homePhone={phoneText(contact.data?.phone)}
            branch={branchName(branches, found.branch_id)}
            extra={[
              { label: "Program", value: programs.name(found.program_id) },
              { label: "Order Type", value: programs.orderType(found.program_id) },
              { label: "Started On", value: dateText(found.started_on) },
              { label: "Next Due", value: dateText(found.next_due_on) },
              { label: "Status", value: <StatusChip status={found.status} label={ENROLMENT_STATUS[found.status]} /> },
              { label: "Reason", value: found.status_reason },
            ]}
            actions={
              <span style={{ display: "inline-flex", gap: 8 }}>
                <Link className="cc-btn cc-btn-stroked" to={`/classic/resupply/resupplyPtientManagement?contact=${found.contact_id}`}>
                  Resupply Orders
                </Link>
                {moves}
              </span>
            }
          />
          <Card title="Products">
            <DataGrid
              label="Products"
              columns={itemColumns}
              rows={due.data?.items ?? []}
              loading={due.isPending}
              error={due.error ? messageOf(due.error) : undefined}
              rowKey={(row) => row.code}
              defaultPageSize={10}
              emptyText="No Records Found."
            />
          </Card>
          <Card title="Resupply Orders">
            <DataGrid
              label="Resupply Orders"
              columns={cycleColumns}
              rows={cycles.data?.rows ?? []}
              loading={cycles.isPending}
              error={cycles.error ? messageOf(cycles.error) : undefined}
              rowKey={(row) => row.id}
              defaultPageSize={10}
              emptyText="No Records Found."
            />
          </Card>
          <Card title="History">
            <DataGrid
              label="History"
              columns={historyColumns}
              rows={history.data ?? []}
              loading={history.isPending}
              error={history.error ? messageOf(history.error) : undefined}
              rowKey={(row) => `${row.at}-${row.to_status}`}
              defaultPageSize={10}
              emptyText="No Records Found."
            />
          </Card>
          {moving ? (
            <ReasonDialog
              title={`${MOVE_LABEL[moving]} Enrolment`}
              intro={
                moving === "stop"
                  ? "A stopped enrolment cannot be resumed. The resupply order in hand is cancelled."
                  : moving === "pause"
                    ? "The resupply order in hand is cancelled until the enrolment is resumed."
                    : undefined
              }
              busy={busy}
              onClose={() => setMoving(null)}
              onSave={(reason) => void run(() => moveEnrolment(tenant.id, enrolmentId, moving, reason), "Saved Successfully.")}
            />
          ) : null}
          {dateFor ? (
            <MoveDateDialog
              item={dateFor}
              busy={busy}
              onClose={() => setDateFor(null)}
              onSave={(day) => void run(() => setNextDate(tenant.id, enrolmentId, dateFor.code, day), "Saved Successfully.")}
            />
          ) : null}
        </div>
      ) : null}
    </LoadState>
  );
}

function ReasonDialog({
  title,
  intro,
  busy,
  onClose,
  onSave,
}: {
  title: string;
  intro?: string;
  busy: boolean;
  onClose: () => void;
  onSave: (reason: string) => void;
}) {
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  return (
    <Dialog
      title={title}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="cc-btn rs-btn-green"
            disabled={busy}
            onClick={() => (reason.trim() ? onSave(reason) : setError("Reason is Required"))}
          >
            Save
          </button>
        </>
      }
    >
      {intro ? <p style={{ marginTop: 0 }}>{intro}</p> : null}
      <TextArea label="Reason" required rows={3} maxLength={500} value={reason} error={error} onChange={(event) => setReason(event.target.value)} />
    </Dialog>
  );
}

function MoveDateDialog({
  item,
  busy,
  onClose,
  onSave,
}: {
  item: DueItem;
  busy: boolean;
  onClose: () => void;
  onSave: (day: string) => void;
}) {
  const earliest = addDaysIso(item.due_on && item.due_on > todayIso() ? item.due_on : todayIso(), 1);
  const [day, setDay] = useState("");
  const [error, setError] = useState("");
  return (
    <Dialog
      title={`Move Date: ${item.code}`}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="cc-btn rs-btn-green"
            disabled={busy}
            onClick={() => (day && day >= earliest ? onSave(day) : setError(`Choose a date on or after ${dateText(earliest)}.`))}
          >
            Save
          </button>
        </>
      }
    >
      <p style={{ marginTop: 0 }}>Next due {dateText(item.due_on)}. A date is only ever moved later.</p>
      <DateField label="Next Due" required min={earliest} value={day} error={error} onChange={(event) => setDay(event.target.value)} />
    </Dialog>
  );
}

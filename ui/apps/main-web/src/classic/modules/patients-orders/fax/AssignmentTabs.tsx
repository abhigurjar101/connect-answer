import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Clock } from "lucide-react";
import { useState } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchInbox, type Worker } from "../../../../features/intake/api";
import {
  fetchRotation,
  fetchRotationLog,
  saveShift,
  startRotation,
  stopRotation,
  type RotationLogEntry,
  type Shift,
} from "../../../../features/workqueue/Rotation";
import { messageOf } from "../../../../lib/api";
import { Checkbox, DataGrid, Dialog, FormGrid, LoadState, SelectField, TextField, useClassicAccess, useClassicToast, type GridColumn } from "../../../components";
import { mdyTime } from "../shared/format";
import { usePeople } from "../shared/lookups";
import { LABEL, useWorkers } from "./faxShared";

/**
 * "Document Assignment": the people documents go to, their shift, how many each has now and
 * how many they processed, with Start, Stop and Refresh. While automatic assignment runs, a
 * new document goes to the next person on shift, in turn (the work queue's rotation for
 * Intake's incoming faxes). Stopping offers "Deallocate all and stop" or "Keep allocation
 * and stop". "Audit Assignment" is the rotation's log.
 */

export const FAX_QUEUE = "intake_fax";

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const hhmm = (time: string) => time.slice(0, 5);
const shiftText = (shift: Shift | undefined) =>
  !shift || !shift.active ? "" : `${shift.days.length === 7 ? "Every day" : shift.days.map((day) => DAYS[day - 1]).join(", ")} ${hhmm(shift.starts)}-${hhmm(shift.ends)}`;

const ACTION: Record<string, string> = {
  started: "Started",
  stopped: "Stopped",
  assigned: "Assigned",
  released: "Deallocated",
  shift_saved: "Shift saved",
};

function useRotation() {
  const { tenant } = useWorkspace();
  return useQuery({ queryKey: ["classic", "po", "fax-rotation", tenant.id], retry: false, queryFn: () => fetchRotation(tenant.id, FAX_QUEUE) });
}

interface WorkerRow extends Worker {
  assigned: number;
  processed: number;
}

function ShiftDialog({ worker, shift, onClose, onDone }: { worker: WorkerRow; shift: Shift | undefined; onClose: () => void; onDone: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [days, setDays] = useState<number[]>(shift?.days ?? [1, 2, 3, 4, 5]);
  const [starts, setStarts] = useState(hhmm(shift?.starts ?? "08:00"));
  const [ends, setEnds] = useState(hhmm(shift?.ends ?? "17:00"));
  const [active, setActive] = useState(shift?.active ?? true);
  const save = useMutation({
    mutationFn: () => saveShift(tenant.id, FAX_QUEUE, { user_id: worker.user_id, days, starts, ends, active }),
    onSuccess: () => {
      toast.success("Shift saved successfully.");
      onDone();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title={`Shift of ${worker.name}`}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn" disabled={!days.length || save.isPending} onClick={() => save.mutate()}>
            Save
          </button>
        </>
      }
    >
      <div className="po-toolbar">
        {DAYS.map((label, index) => (
          <Checkbox
            key={label}
            label={label}
            checked={days.includes(index + 1)}
            onChange={(event) => setDays(event.target.checked ? [...days, index + 1].sort() : days.filter((day) => day !== index + 1))}
          />
        ))}
      </div>
      <FormGrid>
        <TextField label="Starts" type="time" value={starts} onChange={(event) => setStarts(event.target.value)} />
        <TextField label="Ends" type="time" value={ends} onChange={(event) => setEnds(event.target.value)} />
      </FormGrid>
      <Checkbox label="Takes documents" checked={active} onChange={(event) => setActive(event.target.checked)} />
    </Dialog>
  );
}

function StartDialog({ timeZone, onClose, onDone }: { timeZone: string; onClose: () => void; onDone: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [giveWaiting, setGiveWaiting] = useState(true);
  const start = useMutation({
    mutationFn: () => startRotation(tenant.id, FAX_QUEUE, timeZone, giveWaiting),
    onSuccess: (found) => {
      toast.success(found.given ? `Assignment started; ${found.given} document(s) assigned.` : "Assignment started.");
      onDone();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Start Assignment"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn" disabled={start.isPending} onClick={() => start.mutate()}>
            Start
          </button>
        </>
      }
    >
      <p>New documents go to the next person on shift, in turn.</p>
      <Checkbox label="Also assign the documents nobody has now" checked={giveWaiting} onChange={(event) => setGiveWaiting(event.target.checked)} />
    </Dialog>
  );
}

function StopDialog({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const stop = useMutation({
    mutationFn: (takeBack: boolean) => stopRotation(tenant.id, FAX_QUEUE, takeBack),
    onSuccess: (found) => {
      toast.success(found.taken_back ? `Assignment stopped; ${found.taken_back} document(s) deallocated.` : "Assignment stopped.");
      onDone();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title="Stop Assignment"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn cc-btn-warn" disabled={stop.isPending} onClick={() => stop.mutate(true)}>
            Deallocate all and stop
          </button>
          <button type="button" className="cc-btn" disabled={stop.isPending} onClick={() => stop.mutate(false)}>
            Keep allocation and stop
          </button>
        </>
      }
    >
      <p>Deallocating leaves the open documents the assignment gave out unassigned again.</p>
    </Dialog>
  );
}

export function AssignmentTab() {
  const { tenant } = useWorkspace();
  const client = useQueryClient();
  const access = useClassicAccess();
  const workers = useWorkers();
  const rotation = useRotation();
  const [dialog, setDialog] = useState<"start" | "stop" | null>(null);
  const [editing, setEditing] = useState<WorkerRow | null>(null);
  const faxes = useQuery({
    queryKey: ["classic", "po", "inbox", tenant.id, "assignment"],
    retry: false,
    queryFn: () => fetchInbox(tenant.id, {}),
  });
  const canRun = access.canWrite("workqueue.rotation.change");
  const running = rotation.data?.rotation.running ?? false;
  const shifts = rotation.data?.shifts ?? [];
  const shiftOf = (userId: string) => shifts.find((shift) => shift.user_id === userId);
  const refresh = () => {
    void rotation.refetch();
    void faxes.refetch();
    void client.invalidateQueries({ queryKey: ["classic", "po", "fax-rotation-log"] });
  };
  const all = faxes.data?.faxes ?? [];
  const rows: WorkerRow[] = workers.list.map((worker) => ({
    ...worker,
    assigned: all.filter((fax) => fax.assigned_to === worker.user_id && fax.status !== "processed" && fax.status !== "rejected").length,
    processed: all.filter((fax) => fax.assigned_to === worker.user_id && fax.status === "processed").length,
  }));
  const columns: GridColumn<WorkerRow>[] = [
    { id: "name", header: "Employee", value: (row) => (row.you ? `${row.name} (you)` : row.name) },
    {
      id: "shift",
      header: "Shift",
      value: (row) => shiftText(shiftOf(row.user_id)),
      cell: (row) => (
        <span className="po-row-actions">
          {shiftText(shiftOf(row.user_id)) || "No shift"}
          {canRun ? (
            <button type="button" className="cc-icon-button" title="Set shift" aria-label={`Set shift of ${row.name}`} onClick={() => setEditing(row)}>
              <Clock size={14} aria-hidden />
            </button>
          ) : null}
        </span>
      ),
    },
    { id: "assigned", header: LABEL.NO_OF_FAX_ASSIGNED, align: "right" },
    { id: "processed", header: LABEL.FAX_PROCESSED, align: "right" },
  ];
  return (
    <div>
      <p className="cc-field-hint" role="status">
        {rotation.error
          ? messageOf(rotation.error)
          : running
            ? `Automatic assignment is running since ${mdyTime(rotation.data?.rotation.started_at)}.`
            : "Automatic assignment is stopped."}
      </p>
      <LoadState loading={faxes.isPending} error={faxes.error} onRetry={() => void faxes.refetch()}>
        <DataGrid label="Document assignment" columns={columns} rows={rows} rowKey={(row) => row.user_id} emptyText="No one can be assigned documents yet." />
      </LoadState>
      <div className="po-actions">
        {canRun ? (
          <>
            <button type="button" className="cc-btn cc-btn-accent" disabled={running || !rotation.data} onClick={() => setDialog("start")}>
              Start Assignment
            </button>
            <button type="button" className="cc-btn cc-btn-accent" disabled={!running} onClick={() => setDialog("stop")}>
              Stop Assignment
            </button>
          </>
        ) : null}
        <button type="button" className="cc-btn cc-btn-accent" onClick={refresh}>
          Refresh
        </button>
      </div>
      {dialog === "start" && rotation.data ? <StartDialog timeZone={rotation.data.rotation.time_zone} onClose={() => setDialog(null)} onDone={refresh} /> : null}
      {dialog === "stop" ? <StopDialog onClose={() => setDialog(null)} onDone={refresh} /> : null}
      {editing ? <ShiftDialog worker={editing} shift={shiftOf(editing.user_id)} onClose={() => setEditing(null)} onDone={refresh} /> : null}
    </div>
  );
}

/** "Audit Assignment": who started, assigned and stopped automatic assignment, and when. */
export function AuditAssignmentTab() {
  const { tenant } = useWorkspace();
  const people = usePeople();
  const [action, setAction] = useState("");
  const log = useQuery({ queryKey: ["classic", "po", "fax-rotation-log", tenant.id], retry: false, queryFn: () => fetchRotationLog(tenant.id, FAX_QUEUE) });
  const rows = (log.data ?? []).filter((entry) => !action || entry.action === action);
  const columns: GridColumn<RotationLogEntry>[] = [
    { id: "action", header: "Action", value: (row) => ACTION[row.action] ?? row.action },
    { id: "employee", header: "Employee", value: (row) => people.nameOf(row.user_id) },
    { id: "documents", header: LABEL.FAX_ID, value: (row) => (row.record_id ? row.record_id.replace(/-/g, "").slice(0, 8).toUpperCase() : "") },
    { id: "detail", header: "Detail" },
    { id: "by", header: "Done By", value: (row) => people.nameOf(row.by) || (row.by ? "" : "System") },
    { id: "on", header: "Done On", value: (row) => mdyTime(row.at) },
  ];
  return (
    <div>
      <DataGrid
        label="Audit assignment"
        columns={columns}
        rows={rows}
        rowKey={(row) => row.id}
        loading={log.isPending}
        error={log.error ? messageOf(log.error) : undefined}
        emptyText="No assignment changes recorded."
        toolbar={
          <SelectField
            label="Action"
            placeholder="All"
            options={Object.entries(ACTION).map(([value, label]) => ({ value, label }))}
            value={action}
            onChange={(event) => setAction(event.target.value)}
          />
        }
      />
    </div>
  );
}

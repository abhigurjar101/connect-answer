import { useState } from "react";

import { useWorkspace } from "../../app/WorkspaceContext";
import { apiCall } from "../../lib/api";
import { fetchPeople } from "../workspace/api";
import { dateTimeText, yesNo } from "../records/format";
import { useLoad, useSaver } from "../records/hooks";
import { CheckBox, Chip, DataTable, Fields, FormCard, Section, SelectBox, States, TextBox, type Column } from "../records/kit";
import { useWho } from "../records/people";

/** Automatic assignment by shift: each queue that takes it (Intake's incoming faxes first)
 *  gives a new record to the next person on shift, in turn, while it runs. Starting and
 *  stopping are logged; a person can still reassign any record by hand. Typed here by
 *  hand until the contract is generated again. */

export interface RotationQueue {
  key: string;
  label: string;
}

export interface Rotation {
  queue: string;
  running: boolean;
  time_zone: string;
  last_user_id: string | null;
  started_at: string | null;
  started_by: string | null;
  stopped_at: string | null;
  stopped_by: string | null;
}

export interface Shift {
  id: string;
  user_id: string;
  /** 1 is Monday, 7 is Sunday. */
  days: number[];
  starts: string;
  ends: string;
  active: boolean;
  updated_at: string | null;
  updated_by: string | null;
}

export interface RotationState {
  rotation: Rotation;
  shifts: Shift[];
  given: number;
  taken_back: number;
}

export interface RotationLogEntry {
  id: string;
  action: string;
  at: string;
  by: string | null;
  user_id: string | null;
  record_id: string | null;
  detail: string;
}

const base = (tenantId: string) => `/tenants/${tenantId}/workqueue/rotations`;

export const fetchRotationQueues = (tenantId: string) => apiCall<{ queues: RotationQueue[] }>(base(tenantId)).then((found) => found.queues);
export const fetchRotation = (tenantId: string, queue: string) => apiCall<RotationState>(`${base(tenantId)}/${queue}`);
export const saveShift = (tenantId: string, queue: string, shift: { user_id: string; days: number[]; starts: string; ends: string; active: boolean }) =>
  apiCall<RotationState>(`${base(tenantId)}/${queue}/shifts`, { method: "PUT", body: shift });
export const startRotation = (tenantId: string, queue: string, timeZone: string, giveWaiting: boolean) =>
  apiCall<RotationState>(`${base(tenantId)}/${queue}/start`, { method: "POST", body: { time_zone: timeZone, give_waiting: giveWaiting } });
export const stopRotation = (tenantId: string, queue: string, takeBack: boolean) =>
  apiCall<RotationState>(`${base(tenantId)}/${queue}/stop`, { method: "POST", body: { take_back: takeBack } });
export const fetchRotationLog = (tenantId: string, queue: string) =>
  apiCall<{ entries: RotationLogEntry[] }>(`${base(tenantId)}/${queue}/log`).then((found) => found.entries);

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const ZONES = ["America/New_York", "America/Chicago", "America/Denver", "America/Phoenix", "America/Los_Angeles", "America/Anchorage", "Pacific/Honolulu"];

const daysText = (days: number[]) => (days.length === 7 ? "Every day" : days.map((day) => DAYS[day - 1]).join(", "));
const hhmm = (time: string) => time.slice(0, 5);

const ACTION_WORD: Record<string, string> = {
  started: "Started",
  stopped: "Stopped",
  assigned: "Given",
  released: "Taken back",
  shift_saved: "Shift saved",
};

/** Every queue that takes assignment by shift. */
export function Rotations() {
  const { tenant } = useWorkspace();
  const queues = useLoad(() => fetchRotationQueues(tenant.id), [tenant.id]);
  return (
    <States state={queues} what="Assignment by shift">
      {(rows) => (
        <div className="ws-stack">
          {rows.map((queue) => (
            <QueueRotation key={queue.key} queue={queue} />
          ))}
        </div>
      )}
    </States>
  );
}

function QueueRotation({ queue }: { queue: RotationQueue }) {
  const { tenant } = useWorkspace();
  const saver = useSaver();
  const who = useWho();
  const state = useLoad(() => fetchRotation(tenant.id, queue.key), [tenant.id, queue.key]);
  const log = useLoad(() => fetchRotationLog(tenant.id, queue.key), [tenant.id, queue.key]);
  const [editing, setEditing] = useState<Shift | "new" | null>(null);
  const [starting, setStarting] = useState(false);
  const [stopping, setStopping] = useState(false);
  const after = (next: RotationState) => {
    state.setData(next);
    log.refresh();
  };

  const shiftColumns: Column<Shift>[] = [
    { key: "who", label: "Person", head: true, sort: (row) => who(row.user_id), cell: (row) => who(row.user_id) },
    { key: "days", label: "Days", cell: (row) => daysText(row.days) },
    { key: "hours", label: "Hours", cell: (row) => `${hhmm(row.starts)} to ${hhmm(row.ends)}${row.ends < row.starts ? " (next day)" : ""}` },
    { key: "active", label: "On the rotation", cell: (row) => yesNo(row.active) },
  ];
  const logColumns: Column<RotationLogEntry>[] = [
    { key: "at", label: "When", cell: (row) => dateTimeText(row.at) },
    { key: "what", label: "What", head: true, cell: (row) => ACTION_WORD[row.action] ?? row.action },
    { key: "person", label: "Person", cell: (row) => who(row.user_id) },
    { key: "detail", label: "Detail", cell: (row) => row.detail },
    { key: "by", label: "By", cell: (row) => (row.by ? who(row.by) : "Automatic") },
  ];

  return (
    <States state={state} what={queue.label}>
      {(found) => (
        <Section
          title={`${queue.label}: assignment by shift`}
          description="While it runs, each new record goes to the next person on shift, in turn. Anyone allowed can still reassign a record by hand."
          pad={false}
          actions={
            found.rotation.running ? (
              <button type="button" className="button button-secondary" disabled={stopping} onClick={() => setStopping(true)}>
                Stop
              </button>
            ) : (
              <button type="button" className="button" disabled={starting} onClick={() => setStarting(true)}>
                Start
              </button>
            )
          }
        >
          <p className="ad-card-pad">
            {found.rotation.running ? (
              <>
                <Chip tone="accent">Running</Chip> since {dateTimeText(found.rotation.started_at)}, by {who(found.rotation.started_by)}. Time zone {found.rotation.time_zone}.
              </>
            ) : (
              <>
                <Chip tone="quiet">Stopped</Chip>
                {found.rotation.stopped_at ? ` since ${dateTimeText(found.rotation.stopped_at)}, by ${who(found.rotation.stopped_by)}.` : " Never started."}
              </>
            )}
          </p>
          {starting ? (
            <StartForm
              busy={saver.busy}
              zone={found.rotation.time_zone}
              onCancel={() => setStarting(false)}
              onStart={(zone, giveWaiting) =>
                void saver.run(() => startRotation(tenant.id, queue.key, zone, giveWaiting), "", {
                  after: (next) => {
                    setStarting(false);
                    after(next);
                  },
                })
              }
            />
          ) : null}
          {stopping ? (
            <StopForm
              busy={saver.busy}
              onCancel={() => setStopping(false)}
              onStop={(takeBack) =>
                void saver.run(() => stopRotation(tenant.id, queue.key, takeBack), "Assignment by shift stopped.", {
                  after: (next) => {
                    setStopping(false);
                    after(next);
                  },
                })
              }
            />
          ) : null}
          {editing ? (
            <ShiftForm
              shift={editing === "new" ? null : editing}
              busy={saver.busy}
              onCancel={() => setEditing(null)}
              onSave={(shift) =>
                void saver.run(() => saveShift(tenant.id, queue.key, shift), "Shift saved.", {
                  after: (next) => {
                    setEditing(null);
                    after(next);
                  },
                })
              }
            />
          ) : null}
          <div className="ad-card-pad ws-actions">
            <button type="button" className="button button-secondary" disabled={editing !== null} onClick={() => setEditing("new")}>
              Add a shift
            </button>
          </div>
          <DataTable
            caption="Shifts"
            columns={shiftColumns}
            rows={found.shifts}
            rowKey={(row) => row.id}
            empty="No shifts yet. Add one for each person who works this queue."
            actions={(row) => (
              <button type="button" className="ad-link" aria-label={`Change the shift of ${who(row.user_id)}`} onClick={() => setEditing(row)}>
                Change
              </button>
            )}
          />
          <h3 className="ad-card-pad">Log</h3>
          <States state={log} what="The log">
            {(rows) => <DataTable caption="Assignment log" columns={logColumns} rows={rows} rowKey={(row) => row.id} empty="Nothing yet." />}
          </States>
        </Section>
      )}
    </States>
  );
}

function StartForm({ busy, zone, onStart, onCancel }: { busy: boolean; zone: string; onStart: (zone: string, giveWaiting: boolean) => void; onCancel: () => void }) {
  const [timeZone, setTimeZone] = useState(zone);
  const [giveWaiting, setGiveWaiting] = useState(false);
  return (
    <FormCard title="Start assignment by shift" busy={busy} submitLabel="Start" onCancel={onCancel} onSubmit={() => onStart(timeZone, giveWaiting)}>
      <SelectBox label="Shift times are in" blank={null} options={ZONES.map((value) => ({ value, label: value.replace("_", " ") }))} value={timeZone} onChange={setTimeZone} />
      <CheckBox label="Also give out the records nobody has now, in turn" checked={giveWaiting} onChange={setGiveWaiting} />
    </FormCard>
  );
}

function StopForm({ busy, onStop, onCancel }: { busy: boolean; onStop: (takeBack: boolean) => void; onCancel: () => void }) {
  const [takeBack, setTakeBack] = useState(false);
  return (
    <FormCard title="Stop assignment by shift" busy={busy} submitLabel="Stop" onCancel={onCancel} onSubmit={() => onStop(takeBack)}>
      <p>New records stay unassigned until someone takes them.</p>
      <CheckBox
        label="Take back the open records it gave that are still with the same person"
        hint="A record someone reassigned by hand is never taken back."
        checked={takeBack}
        onChange={setTakeBack}
      />
    </FormCard>
  );
}

function ShiftForm({ shift, busy, onSave, onCancel }: { shift: Shift | null; busy: boolean; onSave: (shift: { user_id: string; days: number[]; starts: string; ends: string; active: boolean }) => void; onCancel: () => void }) {
  const { tenant } = useWorkspace();
  const people = useLoad(() => fetchPeople(tenant.id), [tenant.id]);
  const [userId, setUserId] = useState(shift?.user_id ?? "");
  const [days, setDays] = useState<number[]>(shift?.days ?? [1, 2, 3, 4, 5]);
  const [starts, setStarts] = useState(hhmm(shift?.starts ?? "08:00"));
  const [ends, setEnds] = useState(hhmm(shift?.ends ?? "17:00"));
  const [active, setActive] = useState(shift?.active ?? true);
  const [problem, setProblem] = useState("");
  const members = people.data?.members ?? [];
  return (
    <FormCard
      title={shift ? "Change the shift" : "Add a shift"}
      busy={busy}
      onCancel={onCancel}
      onSubmit={() => {
        if (!userId) return setProblem("Choose the person.");
        if (days.length === 0) return setProblem("Choose at least one day.");
        if (!starts || !ends || starts === ends) return setProblem("The shift starts and ends at different times.");
        setProblem("");
        onSave({ user_id: userId, days: [...days].sort(), starts, ends, active });
      }}
    >
      <Fields>
        {shift ? (
          <p>
            <strong>{members.find((member) => member.user_id === shift.user_id)?.full_name ?? "This person"}</strong>
          </p>
        ) : (
          <SelectBox
            label="Person"
            required
            options={members.map((member) => ({ value: member.user_id, label: member.full_name || member.email }))}
            value={userId}
            onChange={setUserId}
            hint="Only people allowed to work the queue can be on its shifts."
          />
        )}
        <TextBox label="Starts" type="time" required value={starts} onChange={setStarts} />
        <TextBox label="Ends" type="time" required value={ends} onChange={setEnds} hint="Earlier than the start: the shift ends the next day." />
      </Fields>
      <fieldset className="ws-field">
        <legend>Days</legend>
        {DAYS.map((label, index) => (
          <label key={label} className="ad-tick">
            <input
              type="checkbox"
              checked={days.includes(index + 1)}
              onChange={(event) => setDays(event.target.checked ? [...days, index + 1] : days.filter((day) => day !== index + 1))}
            />
            {label}
          </label>
        ))}
      </fieldset>
      <CheckBox label="On the rotation" checked={active} onChange={setActive} hint="Off: the shift is kept but the person is not given records." />
      {problem ? (
        <p className="error" role="alert">
          {problem}
        </p>
      ) : null}
    </FormCard>
  );
}

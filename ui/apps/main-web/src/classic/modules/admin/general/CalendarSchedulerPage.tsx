import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { putRecord, recordBy, recordText } from "../../../../features/reference/records";
import { reassignAppointment } from "../../../../features/scheduling/routesApi";
import {
  addResource,
  fetchAppointments,
  fetchHours,
  fetchResources,
  fetchTypes,
  RESOURCE_KIND,
  saveHours,
  saveResource,
  setResourceActive,
  WEEKDAY,
  type Interval,
  type Resource,
} from "../../../../features/scheduling/api";
import { fetchBranches, type Branch } from "../../../../features/workspace/api";
import {
  DataGrid,
  Dialog,
  FormGrid,
  LoadState,
  SelectField,
  Tabs,
  TextArea,
  TextField,
  useClassicAccess,
  useConfirm,
  type GridColumn,
} from "../../../components";
import "../admin.css";
import { GridButtons, activeLabel, useAdminAction, useTenantId, words } from "../shared";
import { recordsKey, useRecords } from "../other/RecordGrid";

/** The appointment states still to happen, the ones a reassigned resource hands over. */
const LIVE = new Set(["requested", "booked", "confirmed", "en_route"]);

/**
 * The old "Calendar & Scheduler" page (resource working hours): tabs "By Branch" and
 * "By Resource". Each picks a branch or resource and shows its working week (TIME by day),
 * with "Clear"; a resource opens the "General Information" dialog (Branch, Resource,
 * Appointment Booking Type, Max Booking Per Slot, Reassign Resource, Note). Data: the
 * scheduling module's resources, branch and resource hours, and appointment types; the
 * booking type and note are the resource's setup record; Reassign Resource moves the
 * resource's upcoming appointments to another resource.
 */

const resourcesKey = (tenantId: string) => ["classic", "admin", "scheduling-resources", tenantId];
const hoursKey = (tenantId: string, id: string, branch: boolean) => ["classic", "admin", "hours", tenantId, id, branch];

export function CalendarSchedulerPage() {
  return (
    <div className="ca-admin-page">
      <Tabs
        label="Calendar & Scheduler"
        items={[
          { id: "branch", label: "By Branch", content: <ByBranch /> },
          { id: "resource", label: "By Resource", content: <ByResource /> },
        ]}
      />
    </div>
  );
}

function ByBranch() {
  const tenantId = useTenantId();
  const branches = useQuery({ queryKey: ["classic", "admin", "branches", tenantId], queryFn: () => fetchBranches(tenantId) });
  const [branchId, setBranchId] = useState("");
  return (
    <LoadState loading={branches.isPending} error={branches.error}>
      <GridButtons>
        <SelectField
          label="Branch Office"
          placeholder="Select"
          value={branchId}
          options={(branches.data ?? []).map((branch: Branch) => ({ value: branch.id, label: branch.name }))}
          onChange={(event) => setBranchId(event.target.value)}
        />
        <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setBranchId("")}>
          Clear
        </button>
      </GridButtons>
      {branchId ? <WeekHours id={branchId} branch /> : null}
    </LoadState>
  );
}

function ByResource() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const confirm = useConfirm();
  const action = useAdminAction();
  const resources = useQuery({
    queryKey: resourcesKey(tenantId),
    queryFn: () => fetchResources(tenantId, { include_inactive: true, limit: 500 }),
  });
  const branches = useQuery({ queryKey: ["classic", "admin", "branches", tenantId], queryFn: () => fetchBranches(tenantId) });
  const [resourceId, setResourceId] = useState("");
  const [editing, setEditing] = useState<Resource | "new" | null>(null);
  const branchName = new Map((branches.data ?? []).map((branch) => [branch.id, branch.name]));
  const canChange = access.canWrite("scheduling.settings.change");

  const columns: GridColumn<Resource>[] = [
    { id: "status", header: "Status", value: (row) => activeLabel(row.active) },
    { id: "name", header: "Resource" },
    { id: "kind", header: "Type", value: (row) => RESOURCE_KIND[row.kind] ?? words(row.kind) },
    { id: "branch", header: "Branch Office", value: (row) => (row.branch_id ? (branchName.get(row.branch_id) ?? "") : "") },
    { id: "capacity", header: "Max Booking Per Slot", value: (row) => row.capacity },
  ];

  return (
    <LoadState loading={resources.isPending} error={resources.error} onRetry={() => void resources.refetch()}>
      <GridButtons>
        <SelectField
          label="Resource"
          placeholder="Select"
          value={resourceId}
          options={(resources.data?.rows ?? []).map((resource) => ({ value: resource.id, label: resource.name }))}
          onChange={(event) => setResourceId(event.target.value)}
        />
        <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setResourceId("")}>
          Clear
        </button>
      </GridButtons>
      {resourceId ? <WeekHours id={resourceId} /> : null}
      <DataGrid
        label="Resources"
        columns={columns}
        rows={resources.data?.rows ?? []}
        rowKey={(row) => row.id}
        onRowClick={canChange ? setEditing : undefined}
        toolbar={
          canChange ? (
            <GridButtons>
              <button type="button" className="cc-btn" onClick={() => setEditing("new")}>
                Add Resource
              </button>
            </GridButtons>
          ) : undefined
        }
      />
      {editing ? (
        <ResourceDialog
          resource={editing === "new" ? null : editing}
          branches={branches.data ?? []}
          others={resources.data?.rows ?? []}
          onClose={() => setEditing(null)}
          onActive={async (resource) => {
            const turningOff = resource.active;
            if (turningOff && !(await confirm({ message: `Deactivate ${resource.name}?`, danger: true }))) return;
            void action.run(() => setResourceActive(tenantId, resource.id, !resource.active), "Saved successfully.", {
              refresh: [resourcesKey(tenantId)],
              after: () => setEditing(null),
            });
          }}
        />
      ) : null}
    </LoadState>
  );
}

function ResourceDialog({
  resource,
  branches,
  others,
  onClose,
  onActive,
}: {
  resource: Resource | null;
  branches: Branch[];
  others: Resource[];
  onClose: () => void;
  onActive: (resource: Resource) => void;
}) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const types = useQuery({ queryKey: ["classic", "admin", "appointment-types", tenantId], queryFn: () => fetchTypes(tenantId) });
  const [name, setName] = useState(resource?.name ?? "");
  const [kind, setKind] = useState(resource?.kind ?? "person");
  const [branchId, setBranchId] = useState(resource?.branch_id ?? "");
  const [capacity, setCapacity] = useState(String(resource?.capacity ?? 1));
  const [error, setError] = useState("");
  const extras = useRecords("scheduling", "resource_extras");
  const extra = resource ? recordBy(extras.data?.records, "resource_id", resource.id) : undefined;
  const [details, setDetails] = useState<{ appointment_type_id: string; note: string } | null>(null);
  const shown = details ?? { appointment_type_id: recordText(extra?.values.appointment_type_id), note: recordText(extra?.values.note) };
  const [reassignTo, setReassignTo] = useState("");

  const save = () => {
    if (!name.trim()) return setError("Resource is Required");
    const body = { name: name.trim(), branch_id: branchId || null, capacity: Math.max(1, Number(capacity) || 1) };
    void action.run(
      async () => {
        const saved = resource ? await saveResource(tenantId, resource.id, body) : await addResource(tenantId, { ...body, kind: kind as "person" });
        if (details)
          await putRecord(tenantId, "scheduling", "resource_extras", extra, {
            values: { resource_id: saved.id, appointment_type_id: shown.appointment_type_id || null, note: shown.note },
          });
        let moved = 0;
        if (resource && reassignTo) {
          const upcoming = await fetchAppointments(tenantId, { resource_id: resource.id, starts: new Date().toISOString(), limit: 500 });
          for (const appointment of upcoming.rows.filter((row) => LIVE.has(row.status))) {
            await reassignAppointment(tenantId, appointment.id, reassignTo, `Resource ${resource.name} reassigned`);
            moved += 1;
          }
        }
        return moved;
      },
      reassignTo ? "Saved successfully. Upcoming appointments were moved." : "Saved successfully.",
      { refresh: [resourcesKey(tenantId), recordsKey(tenantId, "scheduling", "resource_extras")], after: onClose },
    );
  };

  return (
    <Dialog
      title="General Information"
      width={720}
      onClose={onClose}
      actions={
        <>
          {resource ? (
            <button type="button" className="cc-btn cc-btn-stroked" onClick={() => onActive(resource)}>
              {resource.active ? "Deactivate" : "Activate"}
            </button>
          ) : null}
          <button type="button" className="cc-btn" disabled={action.busy} onClick={save}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <FormGrid>
        <SelectField
          label="Branch"
          placeholder="Select"
          value={branchId}
          options={branches.map((branch) => ({ value: branch.id, label: branch.name }))}
          onChange={(event) => setBranchId(event.target.value)}
        />
        <TextField label="Resource" required value={name} error={error} onChange={(event) => setName(event.target.value)} />
        <SelectField
          label="Resource Type"
          value={kind}
          disabled={Boolean(resource)}
          options={Object.entries(RESOURCE_KIND).map(([value, label]) => ({ value, label }))}
          onChange={(event) => setKind(event.target.value)}
        />
        <SelectField
          label="Appointment Booking Type"
          placeholder="Select"
          value={shown.appointment_type_id}
          options={(types.data ?? []).map((type) => ({ value: type.id, label: type.name }))}
          onChange={(event) => setDetails({ ...shown, appointment_type_id: event.target.value })}
        />
        <TextField label="Max Booking Per Slot" type="number" min={1} value={capacity} onChange={(event) => setCapacity(event.target.value)} />
        <SelectField
          label="Reassign Resource"
          placeholder="Search"
          value={reassignTo}
          disabled={!resource}
          hint={resource ? "Moves this resource's upcoming appointments on Save" : undefined}
          options={others.filter((other) => other.id !== resource?.id && other.active).map((other) => ({ value: other.id, label: other.name }))}
          onChange={(event) => setReassignTo(event.target.value)}
        />
      </FormGrid>
      <TextArea label="Note" maxLength={1000} value={shown.note} onChange={(event) => setDetails({ ...shown, note: event.target.value })} />
    </Dialog>
  );
}

/** One working week: a row per weekday with its start and end times. */
function WeekHours({ id, branch = false }: { id: string; branch?: boolean }) {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const action = useAdminAction();
  const hours = useQuery({ queryKey: hoursKey(tenantId, id, branch), queryFn: () => fetchHours(tenantId, id, branch) });
  const [draft, setDraft] = useState<Interval[] | null>(null);
  const current = draft ?? hours.data ?? [];
  const canChange = access.canWrite("scheduling.settings.change");

  const setDay = (weekday: number, part: "starts" | "ends", value: string) => {
    const others = current.filter((interval) => interval.weekday !== weekday);
    const found = current.find((interval) => interval.weekday === weekday) ?? { weekday, starts: "09:00", ends: "17:00" };
    setDraft([...others, { ...found, [part]: value }].sort((a, b) => a.weekday - b.weekday));
  };
  const clearDay = (weekday: number) => setDraft(current.filter((interval) => interval.weekday !== weekday));

  return (
    <LoadState loading={hours.isPending} error={hours.error}>
      <table className="ca-admin-matrix" aria-label={branch ? "Branch hours" : "Resource hours"}>
        <thead>
          <tr>
            <th>{branch ? "USER" : "BRANCH"}</th>
            <th>TIME</th>
            <th>To</th>
            <th aria-label="Clear" />
          </tr>
        </thead>
        <tbody>
          {WEEKDAY.map((day, index) => {
            const weekday = index;
            const interval = current.find((item) => item.weekday === weekday);
            return (
              <tr key={day}>
                <th scope="row">{day}</th>
                <td>
                  <input
                    type="time"
                    aria-label={`${day} from`}
                    value={interval?.starts.slice(0, 5) ?? ""}
                    disabled={!canChange}
                    onChange={(event) => setDay(weekday, "starts", event.target.value)}
                  />
                </td>
                <td>
                  <input
                    type="time"
                    aria-label={`${day} to`}
                    value={interval?.ends.slice(0, 5) ?? ""}
                    disabled={!canChange}
                    onChange={(event) => setDay(weekday, "ends", event.target.value)}
                  />
                </td>
                <td>
                  {interval && canChange ? (
                    <button type="button" className="ca-admin-link" onClick={() => clearDay(weekday)}>
                      Clear
                    </button>
                  ) : null}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {canChange ? (
        <div className="ca-admin-actions">
          <button
            type="button"
            className="cc-btn"
            disabled={action.busy || !draft}
            onClick={() =>
              void action.run(() => saveHours(tenantId, id, current, branch), "Saved successfully.", {
                refresh: [hoursKey(tenantId, id, branch)],
                after: () => setDraft(null),
              })
            }
          >
            Save
          </button>
        </div>
      ) : null}
    </LoadState>
  );
}

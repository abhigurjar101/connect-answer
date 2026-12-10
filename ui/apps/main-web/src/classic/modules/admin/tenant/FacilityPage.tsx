import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";

import {
  addGroup,
  addGroupPlace,
  fetchGroupPlaces,
  fetchGroups,
  fetchPlaces,
  NO_GROUP_DETAILS,
  removeGroupPlace,
  saveGroup,
  setGroupActive,
  type Group,
  type GroupDetails,
  type Place,
} from "../../../../features/directory/api";
import { Checkbox, DataGrid, Dialog, FormGrid, SelectField, StatusChip, Tabs, TextArea, TextField, useClassicAccess, useConfirm, useGridQuery, type GridColumn } from "../../../components";
import { messageOf } from "../../../../lib/api";
import "../admin.css";
import { ADMIN_BASE, GridButtons, activeLabel, useAdminAction, useTenantId } from "../shared";
import { useDirectoryLists, useMemberChoices } from "./directoryParts";

/**
 * The old "Facility Group" page: the "Facility Group" tab (groups of facilities, with the
 * facilities of a group in its dialog) and the "Facility" tab (every facility). Facilities
 * are the directory module's places, and groups its facility groups.
 */
export function FacilityPage() {
  return (
    <div className="ca-admin-page">
      <Tabs
        label="Facility Group"
        items={[
          { id: "facilityGroupList", label: "Facility Group", content: <FacilityGroups /> },
          { id: "facility", label: "Facility", content: <Facilities /> },
        ]}
      />
    </div>
  );
}

export const groupsKey = (tenantId: string) => ["classic", "admin", "facility-groups", tenantId];

/** Every group (inactive ones too) and the groups each place is in, for the grids. */
function useGroupsByPlace(tenantId: string) {
  return useQuery({
    queryKey: [...groupsKey(tenantId), "by-place"],
    queryFn: async () => {
      const groups = await fetchGroups(tenantId, true);
      const byPlace = new Map<string, Group[]>();
      for (const group of groups) {
        if (!group.place_count) continue;
        for (const place of await fetchGroupPlaces(tenantId, group.id)) byPlace.set(place.id, [...(byPlace.get(place.id) ?? []), group]);
      }
      return byPlace;
    },
  });
}

function FacilityGroups() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const confirm = useConfirm();
  const action = useAdminAction();
  const [inactive, setInactive] = useState(false);
  const [editing, setEditing] = useState<Group | "new" | null>(null);
  const groups = useQuery({ queryKey: [...groupsKey(tenantId), inactive], queryFn: () => fetchGroups(tenantId, inactive) });
  const canChange = access.canWrite("directory.change");

  const columns: GridColumn<Group>[] = [
    { id: "status", header: "Status", value: (row) => activeLabel(row.active), cell: (row) => <StatusChip status={activeLabel(row.active)} />, width: 110 },
    { id: "name", header: "Facility Group Name" },
    { id: "code", header: "Facility Group Code", value: (row) => row.details?.code ?? "" },
    { id: "phone", header: "Phone", value: (row) => row.details?.phone ?? "", hidden: true },
    { id: "fax", header: "Fax", value: (row) => row.details?.fax ?? "", hidden: true },
    { id: "email", header: "Email", value: (row) => row.details?.email ?? "", hidden: true },
    { id: "place_count", header: "Facilities" },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) =>
        canChange ? (
          <button
            type="button"
            className="ca-admin-link"
            onClick={async (event) => {
              event.stopPropagation();
              if (await confirm({ message: `${row.active ? "Deactivate" : "Activate"} the group ${row.name}?`, danger: row.active }))
                await action.run(() => setGroupActive(tenantId, row.id, !row.active), "Facility Group updated successfully.", { refresh: [groupsKey(tenantId)] });
            }}
          >
            {row.active ? "Deactivate" : "Activate"}
          </button>
        ) : null,
    },
  ];

  return (
    <>
      <DataGrid
        label="Facility Group"
        columns={columns}
        rows={groups.data ?? []}
        loading={groups.isPending}
        error={groups.error ? messageOf(groups.error) : undefined}
        rowKey={(row) => row.id}
        onRowClick={(row) => setEditing(row)}
        storageKey="admin-facility-groups"
        exportName="facility-groups"
        toolbar={
          <GridButtons>
            {canChange ? (
              <button type="button" className="cc-btn" onClick={() => setEditing("new")}>
                Add Facility Group
              </button>
            ) : null}
            <Checkbox label="Show Inactive" checked={inactive} onChange={(event) => setInactive(event.target.checked)} />
          </GridButtons>
        }
      />
      {editing ? <GroupDialog group={editing === "new" ? null : editing} canChange={canChange} onClose={() => setEditing(null)} /> : null}
    </>
  );
}

/** The old Facility Group dialog: name, code, phone, fax, email and notes, and below them
 *  the facilities in the group (added and taken out at once). */
function GroupDialog({ group, canChange, onClose }: { group: Group | null; canChange: boolean; onClose: () => void }) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const [name, setName] = useState(group?.name ?? "");
  const [notes, setNotes] = useState(group?.notes ?? "");
  const [details, setDetails] = useState<GroupDetails>({ ...NO_GROUP_DETAILS, ...(group?.details ?? {}) });
  const [error, setError] = useState<string>();
  const [adding, setAdding] = useState("");
  const membersKey = [...groupsKey(tenantId), "places", group?.id ?? "new"];
  const members = useQuery({ queryKey: membersKey, enabled: Boolean(group), queryFn: () => fetchGroupPlaces(tenantId, group!.id) });
  const choices = useQuery({ queryKey: ["classic", "admin", "facility-choices", tenantId], enabled: Boolean(group) && canChange, queryFn: () => fetchPlaces(tenantId, { limit: 200 }) });
  const set = (field: keyof GroupDetails) => (value: string) => setDetails((before) => ({ ...before, [field]: value }));
  const refresh = [groupsKey(tenantId), membersKey];

  const save = async () => {
    if (!name.trim()) {
      setError("Facility Group Name is Required");
      return;
    }
    setError(undefined);
    const body = { name: name.trim(), notes, details };
    await action.run(() => (group ? saveGroup(tenantId, group.id, body) : addGroup(tenantId, body)), group ? "Facility Group updated successfully." : "Facility Group added successfully.", {
      refresh,
      after: onClose,
    });
  };

  const placeColumns: GridColumn<Place>[] = [
    { id: "status", header: "Status", value: (row) => activeLabel(row.active) },
    { id: "name", header: "Facility Name" },
    { id: "city", header: "City" },
    { id: "state", header: "State" },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) =>
        canChange && group ? (
          <button type="button" className="ca-admin-link" disabled={action.busy} onClick={() => void action.run(() => removeGroupPlace(tenantId, group.id, row.id), "Facility removed from the group.", { refresh })}>
            Remove
          </button>
        ) : null,
    },
  ];
  const inGroup = new Set((members.data ?? []).map((place) => place.id));

  return (
    <Dialog
      title={group ? "Edit Facility Group" : "Add Facility Group"}
      onClose={onClose}
      width={860}
      actions={
        <>
          {canChange ? (
            <button type="button" className="cc-btn" disabled={action.busy} onClick={() => void save()}>
              Save
            </button>
          ) : null}
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <h3 className="ca-admin-section-title">Facility Group Information</h3>
      <FormGrid>
        <TextField label="Facility Group Name" required value={name} error={error} disabled={!canChange} onChange={(event) => setName(event.target.value)} />
        <TextField label="Facility Group Code" value={details.code} disabled={!canChange} onChange={(event) => set("code")(event.target.value)} />
        <TextField label="Phone" value={details.phone} disabled={!canChange} onChange={(event) => set("phone")(event.target.value)} />
        <TextField label="Fax" value={details.fax} disabled={!canChange} onChange={(event) => set("fax")(event.target.value)} />
        <TextField label="Email" value={details.email} disabled={!canChange} onChange={(event) => set("email")(event.target.value)} />
      </FormGrid>
      <TextArea label="Notes" value={notes} disabled={!canChange} onChange={(event) => setNotes(event.target.value)} />
      {group ? (
        <>
          <h3 className="ca-admin-section-title">Facilities</h3>
          {canChange ? (
            <GridButtons>
              <SelectField
                label="Add Facility"
                placeholder="Select"
                options={(choices.data?.rows ?? []).filter((place) => !inGroup.has(place.id)).map((place) => ({ value: place.id, label: place.name }))}
                value={adding}
                onChange={(event) => setAdding(event.target.value)}
              />
              <button
                type="button"
                className="cc-btn cc-btn-stroked"
                disabled={!adding || action.busy}
                onClick={() => void action.run(() => addGroupPlace(tenantId, group.id, adding), "Facility added to the group.", { refresh, after: () => setAdding("") })}
              >
                Add
              </button>
            </GridButtons>
          ) : null}
          <DataGrid label="Facilities in the group" columns={placeColumns} rows={members.data ?? []} rowKey={(row) => row.id} defaultPageSize={10} />
        </>
      ) : null}
    </Dialog>
  );
}

function Facilities() {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const access = useClassicAccess();
  const lists = useDirectoryLists(tenantId);
  const members = useMemberChoices(tenantId);
  const groups = useGroupsByPlace(tenantId);
  const { query, onQueryChange } = useGridQuery();
  const [inactive, setInactive] = useState(false);
  const q = Object.values(query.filters).filter(Boolean).join(" ").trim();
  const places = useQuery({
    queryKey: ["classic", "admin", "facilities", tenantId, q, inactive, query.offset, query.limit],
    queryFn: () => fetchPlaces(tenantId, { q: q || undefined, inactive: inactive || undefined, limit: query.limit, offset: query.offset }),
  });
  const open = (id: string) => navigate(`${ADMIN_BASE}/facility/${id}`);
  const groupsOf = (row: Place) => groups.data?.get(row.id) ?? [];

  const columns: GridColumn<Place>[] = [
    { id: "status", header: "Status", value: (row) => activeLabel(row.active), cell: (row) => <StatusChip status={activeLabel(row.active)} />, filter: false, width: 110 },
    { id: "name", header: "Facility Name" },
    { id: "group", header: "Facility Group Name", value: (row) => groupsOf(row).map((group) => group.name).join(", "), filter: false },
    { id: "marketing", header: "Primary Marketing Rep", value: (row) => members.name(row.rep_user_id), filter: false },
    { id: "location", header: "Location ID", value: (row) => row.details?.location_id ?? "", filter: false, hidden: true },
    { id: "phone", header: "Facility Phone" },
    { id: "group_phone", header: "Facility Group Phone", value: (row) => groupsOf(row).map((group) => group.details?.phone ?? "").filter(Boolean).join(", "), filter: false, hidden: true },
    { id: "lead", header: "Lead Source", value: (row) => lists.label("facility_lead_source", row.details?.lead_source), filter: false, hidden: true },
    { id: "stage", header: "Sales Stage", value: (row) => lists.label("facility_sales_stage", row.details?.sales_stage), filter: false, hidden: true },
    { id: "kind", header: "Type" },
    { id: "next", header: "Next Step", value: (row) => row.details?.next_step ?? "", filter: false, hidden: true },
    { id: "city", header: "Facility City" },
    { id: "state", header: "Facility State" },
    { id: "zip", header: "Facility Zip" },
  ];

  return (
    <DataGrid
      label="Facility"
      columns={columns}
      rows={places.data?.rows ?? []}
      total={places.data?.total}
      query={query}
      onQueryChange={onQueryChange}
      loading={places.isPending}
      error={places.error ? messageOf(places.error) : undefined}
      rowKey={(row) => row.id}
      onRowClick={(row) => open(row.id)}
      storageKey="admin-facilities"
      exportName="facilities"
      toolbar={
        <GridButtons>
          {access.canWrite("directory.change") ? (
            <button type="button" className="cc-btn" onClick={() => open("new")}>
              Add Facility
            </button>
          ) : null}
          <Checkbox label="Show Inactive" checked={inactive} onChange={(event) => setInactive(event.target.checked)} />
        </GridButtons>
      }
    />
  );
}

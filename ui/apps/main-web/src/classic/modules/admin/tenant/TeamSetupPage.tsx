import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import {
  addTeam,
  addTeamMember,
  fetchTeams,
  removeTeamMember,
  saveTeam,
  setTeamActive,
  type Team,
} from "../../../../features/workspace/api";
import { activeMembers } from "../../../../features/workspace/people";
import {
  DataGrid,
  Dialog,
  FormGrid,
  LoadState,
  SelectField,
  StatusChip,
  TextArea,
  TextField,
  useClassicAccess,
  useConfirm,
  type GridColumn,
} from "../../../components";
import "../admin.css";
import { GridButtons, activeLabel, formatDateTime, useAdminAction, useTenantId } from "../shared";

/**
 * The old "Team Setup" page: the team grid (Status, Team Name, Description, Created By,
 * Created On) and the Team Information dialog (Team Name, Description, Users). The new
 * platform adds a team manager, shown as "Reporting To".
 */
export function TeamSetupPage() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const confirm = useConfirm();
  const action = useAdminAction();
  const key = ["classic", "admin", "teams", tenantId];
  const teams = useQuery({ queryKey: key, queryFn: () => fetchTeams(tenantId) });
  const [editing, setEditing] = useState<Team | "new" | null>(null);
  const canChange = access.canWrite("organization.people") || access.canManage;

  const columns: GridColumn<Team>[] = [
    {
      id: "status",
      header: "Status",
      value: (row) => activeLabel(row.active),
      cell: (row) => <StatusChip status={activeLabel(row.active)} />,
      filter: { options: [{ value: "Active", label: "Active" }, { value: "Inactive", label: "Inactive" }] },
      width: 110,
    },
    { id: "name", header: "Team Name" },
    { id: "description", header: "Description" },
    { id: "manager", header: "Reporting To", value: (row) => row.manager?.full_name ?? "" },
    { id: "members", header: "Users", value: (row) => row.members.map((member) => member.full_name || member.email).join(", ") },
    { id: "created_by", header: "Created By", value: (row) => row.created_by_name ?? "" },
    { id: "created_at", header: "Created On", value: (row) => row.created_at, cell: (row) => formatDateTime(row.created_at) },
    {
      id: "action",
      header: "Action",
      filter: false,
      sortable: false,
      value: () => "",
      cell: (row) =>
        canChange ? (
          <span className="ca-admin-buttons">
            <button type="button" className="ca-admin-link" onClick={(event) => (event.stopPropagation(), setEditing(row))}>
              Edit
            </button>
            <button
              type="button"
              className="ca-admin-link"
              onClick={async (event) => {
                event.stopPropagation();
                if (await confirm({ message: `${row.active ? "Deactivate" : "Activate"} the team ${row.name}?`, danger: row.active }))
                  await action.run(() => setTeamActive(tenantId, row.id, !row.active), "Team updated successfully.", { refresh: [key] });
              }}
            >
              {row.active ? "Deactivate" : "Activate"}
            </button>
          </span>
        ) : null,
    },
  ];

  return (
    <div className="ca-admin-page">
      <LoadState loading={teams.isPending} error={teams.error} onRetry={() => void teams.refetch()}>
        <DataGrid
          label="Team Setup"
          columns={columns}
          rows={teams.data ?? []}
          rowKey={(row) => row.id}
          onRowClick={canChange ? (row) => setEditing(row) : undefined}
          storageKey="admin-teams"
          exportName="teams"
          toolbar={
            canChange ? (
              <GridButtons>
                <button type="button" className="cc-btn" onClick={() => setEditing("new")}>
                  Add Team
                </button>
              </GridButtons>
            ) : undefined
          }
        />
      </LoadState>
      {editing ? <TeamDialog team={editing === "new" ? null : editing} onClose={() => setEditing(null)} refreshKey={key} /> : null}
    </div>
  );
}

function TeamDialog({ team, onClose, refreshKey }: { team: Team | null; onClose: () => void; refreshKey: unknown[] }) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const people = useQuery({ queryKey: ["classic", "admin", "active-members", tenantId], queryFn: () => activeMembers(tenantId) });
  const [name, setName] = useState(team?.name ?? "");
  const [description, setDescription] = useState(team?.description ?? "");
  const [manager, setManager] = useState(team?.manager?.user_id ?? "");
  const [members, setMembers] = useState<string[]>(team?.members.map((member) => member.user_id) ?? []);
  const [error, setError] = useState<string>();
  const options = (people.data ?? []).map((member) => ({ value: member.user_id, label: member.full_name || member.email }));

  const save = async () => {
    if (!name.trim()) {
      setError("Team Name is Required");
      return;
    }
    setError(undefined);
    const body = { name: name.trim(), description: description.trim(), manager_user_id: manager || null };
    await action.run(
      async () => {
        const saved = team ? await saveTeam(tenantId, team.id, body) : await addTeam(tenantId, body);
        const before = new Set(saved.members.map((member) => member.user_id));
        for (const id of members) if (!before.has(id)) await addTeamMember(tenantId, saved.id, id);
        for (const id of before) if (!members.includes(id)) await removeTeamMember(tenantId, saved.id, id);
        return saved;
      },
      team ? "Team updated successfully." : "Team added successfully.",
      { refresh: [refreshKey], after: onClose },
    );
  };

  return (
    <Dialog
      title={team ? "Edit Team" : "Add Team"}
      onClose={onClose}
      width={640}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={action.busy} onClick={() => void save()}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <h3 className="ca-admin-section-title">Team Information</h3>
      <FormGrid>
        <TextField label="Team Name" required value={name} error={error} onChange={(event) => setName(event.target.value)} />
        <SelectField label="Reporting To" placeholder="Select" options={options} value={manager} onChange={(event) => setManager(event.target.value)} />
      </FormGrid>
      <TextArea label="Description" value={description} onChange={(event) => setDescription(event.target.value)} />
      <div className="cc-field">
        <label className="cc-field-label" htmlFor="team-users">
          Users
        </label>
        <select
          id="team-users"
          multiple
          size={Math.min(8, Math.max(3, options.length))}
          value={members}
          onChange={(event) => setMembers(Array.from(event.target.selectedOptions, (option) => option.value))}
        >
          {options.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </div>
    </Dialog>
  );
}

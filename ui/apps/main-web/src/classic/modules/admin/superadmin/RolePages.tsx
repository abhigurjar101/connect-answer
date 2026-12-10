import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router";

import {
  copyRole,
  deleteRole,
  fetchRole,
  fetchRoles,
  saveRole,
  setRoleLevel,
  type PermissionLevel,
  type Role,
  type RoleAccess,
} from "../../../../features/workspace/api";
import {
  Checkbox,
  DataGrid,
  Dialog,
  FormGrid,
  LoadState,
  SelectField,
  StatusChip,
  Tabs,
  TextField,
  useClassicAccess,
  useConfirm,
  type GridColumn,
} from "../../../components";
import "../admin.css";
import { addRecord, recordText } from "../../../../features/reference/records";
import { fetchDashboards } from "../../../../features/reporting/api";
import { ADMIN_BASE, GridButtons, formatDate, useAdminAction, useTenantId } from "../shared";
import { recordsKey, useRecordRow } from "../other/RecordGrid";
import "./superadmin.css";

/**
 * The old "Role & Access" screens: the Role tab (role list, Add Role, Clone Role), the
 * Access tab (the functionality list), and a role's own page with its Role and Role
 * Permissions tabs (Denied / Read-Only / Full Control per functionality). A role's Custom
 * Dashboard and Active are its setup record.
 */

export const ROLE_BASE = `${ADMIN_BASE}/role`;
const rolesKey = (tenantId: string) => ["classic", "admin", "roles", tenantId];

export const roleType = (role: Pick<Role, "built_in">) => (role.built_in ? "System" : "Custom");

function useRoles() {
  const tenantId = useTenantId();
  return useQuery({ queryKey: rolesKey(tenantId), queryFn: () => fetchRoles(tenantId) });
}

/** `/role`: the Role and Access tabs. */
export function RoleListPage() {
  const [tab, setTab] = useState("roles");
  return (
    <div className="ca-admin-page">
      <Tabs
        label="Role & Access"
        value={tab}
        onChange={setTab}
        items={[
          { id: "roles", label: "Role", content: <RoleList /> },
          { id: "functionality", label: "Access", content: <FunctionalityList /> },
        ]}
      />
    </div>
  );
}

function RoleList() {
  const roles = useRoles();
  const navigate = useNavigate();
  const access = useClassicAccess();
  const [cloning, setCloning] = useState(false);
  const canChange = access.canWrite("organization.people") || access.canManage;

  const columns: GridColumn<Role>[] = [
    { id: "status", header: "Status", value: () => "Active", cell: () => <StatusChip status="Active" tone="success" />, width: 110 },
    { id: "name", header: "Role Name" },
    { id: "description", header: "Role Description" },
    { id: "type", header: "Role Type", value: roleType, filter: { options: [{ value: "System", label: "System" }, { value: "Custom", label: "Custom" }] } },
    { id: "holders", header: "Users", value: (role) => role.holders, align: "right" },
    { id: "updated_at", header: "Updated On", value: (role) => formatDate(role.updated_at), hidden: true },
  ];

  return (
    <LoadState loading={roles.isPending} error={roles.error} onRetry={() => void roles.refetch()}>
      <DataGrid
        label="Roles"
        columns={columns}
        rows={roles.data ?? []}
        rowKey={(role) => role.code}
        onRowClick={(role) => navigate(`${ROLE_BASE}/${encodeURIComponent(role.code)}`)}
        storageKey="admin-roles"
        exportName="Roles"
        toolbar={
          canChange ? (
            <GridButtons>
              <button type="button" className="cc-btn" onClick={() => navigate(`${ROLE_BASE}/addRole`)}>
                Add Role
              </button>
              <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setCloning(true)}>
                Clone Role
              </button>
            </GridButtons>
          ) : null
        }
      />
      {cloning ? <CloneRoleDialog roles={roles.data ?? []} onClose={() => setCloning(false)} /> : null}
    </LoadState>
  );
}

/** The old "Clone Role" dialog: Copy From, Copy To, and which permissions to carry over. */
function CloneRoleDialog({ roles, onClose }: { roles: Role[]; onClose: () => void }) {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const { run, busy } = useAdminAction();
  const [from, setFrom] = useState("");
  const [name, setName] = useState("");
  const [error, setError] = useState<{ from?: string; name?: string }>({});
  const source = useQuery({ queryKey: ["classic", "admin", "role", tenantId, from], enabled: Boolean(from), queryFn: () => fetchRole(tenantId, from) });
  const features = source.data?.features ?? [];
  /** The features not carried over; everything is carried over to start with. */
  const [left, setLeft] = useState<Set<string>>(new Set());
  const allChosen = features.length > 0 && left.size === 0;

  const submit = async () => {
    const problems = { from: from ? undefined : "Copy From is Required", name: name.trim() ? undefined : "Copy To is Required" };
    setError(problems);
    if (problems.from || problems.name) return;
    await run(
      async () => {
        const made = await copyRole(tenantId, { from_role: from, name: name.trim(), description: "" });
        for (const feature of features)
          if (left.has(feature.code))
            for (const item of feature.functionalities) if (!item.fixed && item.level !== "deny") await setRoleLevel(tenantId, made.role.code, item.code, "deny");
        return made;
      },
      "Role cloned successfully.",
      {
      refresh: [rolesKey(tenantId)],
      after: (made) => {
        onClose();
        navigate(`${ROLE_BASE}/${encodeURIComponent(made.role.code)}`);
      },
      },
    );
  };

  return (
    <Dialog
      title="Clone Role"
      onClose={onClose}
      width={720}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-accent" disabled={busy} onClick={() => void submit()}>
            Clone
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <FormGrid>
        <SelectField
          label="Copy From"
          required
          placeholder="Select"
          options={roles.map((role) => ({ value: role.code, label: role.name }))}
          value={from}
          onChange={(event) => {
            setFrom(event.target.value);
            setLeft(new Set());
          }}
          error={error.from}
        />
        <TextField
          label="Copy To"
          required
          hint="The new role's name"
          value={name}
          maxLength={80}
          onChange={(event) => setName(event.target.value)}
          error={error.name}
        />
      </FormGrid>
      <Checkbox
        label="Select All"
        checked={allChosen}
        disabled={!features.length}
        onChange={(event) => setLeft(event.target.checked ? new Set() : new Set(features.map((feature) => feature.code)))}
      />
      {features.length ? (
        <fieldset className="ca-admin-choices" aria-label="Permissions to copy">
          {features.map((feature) => (
            <Checkbox
              key={feature.code}
              label={feature.name}
              checked={!left.has(feature.code)}
              onChange={(event) => {
                const next = new Set(left);
                if (event.target.checked) next.delete(feature.code);
                else next.add(feature.code);
                setLeft(next);
              }}
            />
          ))}
        </fieldset>
      ) : null}
    </Dialog>
  );
}

interface FunctionalityRow {
  code: string;
  name: string;
  feature: string;
}

/** The old Access tab: every functionality a role can be given. */
function FunctionalityList() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const roles = useRoles();
  const [adding, setAdding] = useState(false);
  const first = roles.data?.[0]?.code;
  const sheet = useQuery({
    queryKey: ["classic", "admin", "role", tenantId, first],
    enabled: Boolean(first),
    queryFn: () => fetchRole(tenantId, first!),
  });
  const rows: FunctionalityRow[] = useMemo(
    () =>
      (sheet.data?.features ?? []).flatMap((feature) =>
        feature.functionalities.map((item) => ({ code: item.code, name: item.name, feature: feature.name })),
      ),
    [sheet.data],
  );
  const columns: GridColumn<FunctionalityRow>[] = [
    { id: "status", header: "Status", value: () => "Active", cell: () => <StatusChip status="Active" tone="success" />, width: 110 },
    { id: "name", header: "Functionality Description" },
    { id: "feature", header: "Functionality Name" },
    { id: "code", header: "Functionality Code" },
  ];
  return (
    <LoadState loading={roles.isPending || (Boolean(first) && sheet.isPending)} error={roles.error ?? sheet.error}>
      <DataGrid
        label="Access"
        columns={columns}
        rows={rows}
        rowKey={(row) => row.code}
        storageKey="admin-functionality"
        exportName="Access"
        toolbar={
          access.canWrite("organization.people") || access.canManage ? (
            <GridButtons>
              <button type="button" className="cc-btn" disabled={!rows.length} onClick={() => setAdding(true)}>
                Add Access
              </button>
            </GridButtons>
          ) : null
        }
      />
      {adding ? <AddAccessDialog roles={roles.data ?? []} functionalities={rows} onClose={() => setAdding(false)} /> : null}
    </LoadState>
  );
}

/** "Add Access": gives a role a level on one functionality. */
function AddAccessDialog({ roles, functionalities, onClose }: { roles: Role[]; functionalities: FunctionalityRow[]; onClose: () => void }) {
  const tenantId = useTenantId();
  const { run, busy } = useAdminAction();
  const [role, setRole] = useState("");
  const [code, setCode] = useState("");
  const [level, setLevel] = useState<PermissionLevel>("read");
  const [errors, setErrors] = useState<{ role?: string; code?: string }>({});
  const submit = async () => {
    const problems = { role: role ? undefined : "Role is Required", code: code ? undefined : "Functionality is Required" };
    setErrors(problems);
    if (problems.role || problems.code) return;
    await run(() => setRoleLevel(tenantId, role, code, level), "Access saved successfully.", {
      refresh: [rolesKey(tenantId), ["classic", "admin", "role", tenantId, role]],
      after: onClose,
    });
  };
  return (
    <Dialog
      title="Add Access"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={busy} onClick={() => void submit()}>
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
          label="Role"
          required
          placeholder="Select"
          options={roles.filter((item) => !item.built_in).map((item) => ({ value: item.code, label: item.name }))}
          value={role}
          error={errors.role}
          onChange={(event) => setRole(event.target.value)}
        />
        <SelectField
          label="Functionality"
          required
          placeholder="Select"
          options={functionalities.map((item) => ({ value: item.code, label: `${item.feature}: ${item.name}` }))}
          value={code}
          error={errors.code}
          onChange={(event) => setCode(event.target.value)}
        />
        <SelectField
          label="Access"
          options={LEVELS.map((choice) => ({ value: choice.level, label: choice.label }))}
          value={level}
          onChange={(event) => setLevel(event.target.value as PermissionLevel)}
        />
      </FormGrid>
    </Dialog>
  );
}

/** A role's Custom Dashboard and Active, kept as its setup record. */
function useRoleSettings(code: string) {
  const tenantId = useTenantId();
  const row = useRecordRow("identity", "role_settings", { field: "role_code", value: code });
  const dashboards = useQuery({
    queryKey: ["classic", "admin", "dashboards", tenantId],
    queryFn: () => fetchDashboards(tenantId, { limit: 200 }).then((page) => page.rows),
    retry: false,
  });
  const options = (dashboards.data ?? []).filter((dashboard) => dashboard.shared).map((dashboard) => ({ value: dashboard.id, label: dashboard.name }));
  return { ...row, options };
}

/** `/role/addRole`: the old Add Role form. A new role starts as a copy of another. */
export function RoleAddPage() {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const roles = useRoles();
  const { run, busy } = useAdminAction();
  const [name, setName] = useState("");
  const [from, setFrom] = useState("");
  const [description, setDescription] = useState("");
  const [dashboard, setDashboard] = useState("");
  const settings = useRoleSettings("");
  const [errors, setErrors] = useState<{ name?: string; from?: string }>({});

  const submit = async () => {
    const problems = { name: name.trim() ? undefined : "Role Description is Required", from: from ? undefined : "Role Type is Required" };
    setErrors(problems);
    if (problems.name || problems.from) return;
    await run(
      async () => {
        const made = await copyRole(tenantId, { from_role: from, name: name.trim(), description: description.trim() });
        if (dashboard) await addRecord(tenantId, "identity", "role_settings", { values: { role_code: made.role.code, dashboard_id: dashboard, active: true } });
        return made;
      },
      "Role saved successfully.",
      {
      refresh: [rolesKey(tenantId), recordsKey(tenantId, "identity", "role_settings")],
      after: (made) => navigate(`${ROLE_BASE}/${encodeURIComponent(made.role.code)}?tab=permissions`),
      },
    );
  };

  return (
    <div className="ca-admin-page">
      <Tabs
        label="Add Role"
        items={[
          {
            id: "roles",
            label: "Role",
            content: (
              <section className="cc-card cc-card-body">
                <FormGrid>
                  <TextField label="Role Description" required value={name} maxLength={80} onChange={(event) => setName(event.target.value)} error={errors.name} />
                  <SelectField
                    label="Role Type"
                    required
                    placeholder="Select"
                    hint="The role whose permissions the new role starts with"
                    options={(roles.data ?? []).map((role) => ({ value: role.code, label: role.name }))}
                    value={from}
                    onChange={(event) => setFrom(event.target.value)}
                    error={errors.from}
                  />
                  <TextField label="Notes" value={description} maxLength={300} onChange={(event) => setDescription(event.target.value)} />
                  <SelectField label="Custom Dashboard" options={settings.options} placeholder="Select" value={dashboard} onChange={(event) => setDashboard(event.target.value)} />
                </FormGrid>
                <div className="ca-admin-actions">
                  <button type="button" className="cc-btn" disabled={busy} onClick={() => void submit()}>
                    Save
                  </button>
                  <button type="button" className="cc-btn cc-btn-stroked" onClick={() => navigate(ROLE_BASE)}>
                    Cancel
                  </button>
                </div>
              </section>
            ),
          },
          { id: "permissions", label: "Role Permissions", content: <p>Save the role first to set its permissions.</p> },
        ]}
      />
    </div>
  );
}

/** `/role/:code`: a role's Role tab and Role Permissions tab. */
export function RoleEditPage() {
  const tenantId = useTenantId();
  const { code = "" } = useParams();
  const [params] = useSearchParams();
  const [tab, setTab] = useState(() => (params.get("tab") === "permissions" ? "permissions" : "roles"));
  const role = useQuery({ queryKey: ["classic", "admin", "role", tenantId, code], queryFn: () => fetchRole(tenantId, code) });
  return (
    <div className="ca-admin-page">
      <LoadState loading={role.isPending} error={role.error} onRetry={() => void role.refetch()}>
        {role.data ? (
          <Tabs
            label="Role"
            value={tab}
            onChange={setTab}
            items={[
              { id: "roles", label: "Role", content: <RoleForm sheet={role.data} /> },
              { id: "permissions", label: "Role Permissions", content: <RolePermissions sheet={role.data} /> },
            ]}
          />
        ) : null}
      </LoadState>
    </div>
  );
}

function RoleForm({ sheet }: { sheet: RoleAccess }) {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const confirm = useConfirm();
  const { run, busy } = useAdminAction();
  const [name, setName] = useState(sheet.role.name);
  const [description, setDescription] = useState(sheet.role.description);
  const [error, setError] = useState("");
  const locked = Boolean(sheet.locked);
  const key = ["classic", "admin", "role", tenantId, sheet.role.code];
  const settings = useRoleSettings(sheet.role.code);
  const [chosen, setChosen] = useState<{ dashboard_id: string; active: boolean } | null>(null);
  const shown = chosen ?? { dashboard_id: recordText(settings.row?.values.dashboard_id), active: settings.row?.values.active !== false };

  const submit = async () => {
    if (!name.trim()) {
      setError("Role Description is Required");
      return;
    }
    setError("");
    if (!locked)
      await run(() => saveRole(tenantId, sheet.role.code, { name: name.trim(), description: description.trim() }), "Role saved successfully.", {
        refresh: [key, rolesKey(tenantId)],
      });
    if (chosen) {
      await settings.save({ dashboard_id: chosen.dashboard_id || null, active: chosen.active });
      setChosen(null);
    }
  };

  const remove = async () => {
    if (!(await confirm({ message: `Delete the role "${sheet.role.name}"?`, danger: true, confirmLabel: "Delete" }))) return;
    await run(() => deleteRole(tenantId, sheet.role.code), "Role deleted successfully.", {
      refresh: [rolesKey(tenantId)],
      after: () => navigate(ROLE_BASE),
    });
  };

  return (
    <section className="cc-card cc-card-body">
      {locked ? (
        <div className="cc-alert" data-tone="info" role="note">
          {sheet.locked}
        </div>
      ) : null}
      <FormGrid>
        <TextField label="Role Description" required value={name} disabled={locked} maxLength={80} onChange={(event) => setName(event.target.value)} error={error} />
        <TextField label="Role Type" value={roleType(sheet.role)} disabled />
        <TextField label="Notes" value={description} disabled={locked} maxLength={300} onChange={(event) => setDescription(event.target.value)} />
        <SelectField
          label="Custom Dashboard"
          options={settings.options}
          placeholder="Select"
          value={shown.dashboard_id}
          onChange={(event) => setChosen({ ...shown, dashboard_id: event.target.value })}
        />
        <Checkbox label="Active" checked={shown.active} onChange={(event) => setChosen({ ...shown, active: event.target.checked })} />
      </FormGrid>
      <div className="ca-admin-actions">
        {!locked ? (
          <button type="button" className="cc-btn cc-btn-warn" disabled={busy || sheet.role.holders > 0} title={sheet.role.holders > 0 ? "People still hold this role" : undefined} onClick={() => void remove()}>
            Delete
          </button>
        ) : null}
        <button type="button" className="cc-btn" disabled={busy || settings.busy || (locked && !chosen)} onClick={() => void submit()}>
          Update
        </button>
        <button type="button" className="cc-btn cc-btn-stroked" onClick={() => navigate(ROLE_BASE)}>
          Cancel
        </button>
      </div>
    </section>
  );
}

const LEVELS: { level: PermissionLevel; label: string }[] = [
  { level: "deny", label: "Denied" },
  { level: "read", label: "Read-Only" },
  { level: "write", label: "Full Control" },
];

/** The old Role Permissions tab: the features on the left (with a search), the chosen
 *  feature's functionalities on the right with a Denied / Read-Only / Full Control choice. */
function RolePermissions({ sheet }: { sheet: RoleAccess }) {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const { run, busy } = useAdminAction();
  const [search, setSearch] = useState("");
  const [feature, setFeature] = useState(sheet.features[0]?.code ?? "");
  const [changes, setChanges] = useState<Record<string, PermissionLevel>>({});
  const locked = Boolean(sheet.locked);
  const shown = sheet.features.filter((item) => item.name.toLowerCase().includes(search.toLowerCase()));
  const current = sheet.features.find((item) => item.code === feature);
  const levelOf = (code: string, saved: PermissionLevel) => changes[code] ?? saved;

  const setAll = (level: PermissionLevel) => {
    if (!current) return;
    const next = { ...changes };
    for (const item of current.functionalities) if (!item.fixed) next[item.code] = level;
    setChanges(next);
  };

  const save = async () => {
    const pending = Object.entries(changes);
    if (!pending.length) return;
    await run(
      async () => {
        for (const [code, level] of pending) await setRoleLevel(tenantId, sheet.role.code, code, level);
      },
      "Role permissions saved successfully.",
      { refresh: [["classic", "admin", "role", tenantId, sheet.role.code]], after: () => setChanges({}) },
    );
  };

  return (
    <div className="ca-sa-split">
      <section className="cc-card cc-card-body" aria-label="Permission groups">
        <TextField label="Search" value={search} onChange={(event) => setSearch(event.target.value)} />
        <ul className="ca-sa-list">
          {shown.map((item) => (
            <li key={item.code}>
              <button type="button" aria-current={item.code === feature} onClick={() => setFeature(item.code)}>
                {item.name}
              </button>
            </li>
          ))}
        </ul>
      </section>
      <section className="cc-card" aria-label={current?.name ?? "Permissions"}>
        <div className="cc-card-head">
          <span>{current?.name}</span>
          <span style={{ marginLeft: "auto" }} className="ca-sa-badge">
            Role: {sheet.role.name}
          </span>
        </div>
        <div className="cc-card-body">
          <table className="ca-admin-matrix">
            <thead>
              <tr>
                <th>Name</th>
                {LEVELS.map((choice) => (
                  <th key={choice.level}>
                    <label>
                      <input type="radio" name="all-levels" disabled={locked} onChange={() => setAll(choice.level)} /> {choice.label}
                    </label>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {(current?.functionalities ?? []).map((item) => (
                <tr key={item.code}>
                  <td title={item.fixed || undefined}>{item.name}</td>
                  {LEVELS.map((choice) => (
                    <td key={choice.level}>
                      <input
                        type="radio"
                        aria-label={`${item.name}: ${choice.label}`}
                        name={`level-${item.code}`}
                        checked={levelOf(item.code, item.level) === choice.level}
                        disabled={locked || Boolean(item.fixed)}
                        onChange={() => setChanges({ ...changes, [item.code]: choice.level })}
                      />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
          <div className="ca-admin-actions">
            <button type="button" className="cc-btn" disabled={busy || locked || !Object.keys(changes).length} onClick={() => void save()}>
              Save
            </button>
            <button type="button" className="cc-btn cc-btn-stroked" onClick={() => (Object.keys(changes).length ? setChanges({}) : navigate(ROLE_BASE))}>
              Cancel
            </button>
          </div>
        </div>
      </section>
    </div>
  );
}

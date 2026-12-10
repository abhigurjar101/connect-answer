import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router";

import {
  changeMemberRole,
  emptyStaffProfile,
  fetchAccounts,
  fetchActivity,
  fetchMemberProfile,
  fetchPeople,
  fetchPersonAccess,
  fetchRoles,
  fetchTeams,
  removeMember,
  saveMemberProfile,
  sendResetLink,
  setAccountActive,
  setPersonLevel,
  unlockAccount,
  type ActivityEntry,
  type FunctionalityAccess,
  type PermissionLevel,
  type StaffProfile,
  type Team,
} from "../../../../features/workspace/api";
import { roleChoices } from "../../../../features/workspace/people";
import {
  Card,
  DataGrid,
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
import { ADMIN_BASE, GridButtons, formatDateTime, useAdminAction, useTenantId } from "../shared";
import { useStaffProfileOptions, withSaved } from "./staffProfileParts";
import { usersKey, userRows } from "./UsersPage";
import { ZONE_OPTIONS } from "./zones";

/**
 * The old "Edit User" page: the user's details and role, the account actions (Reset
 * Password, Deactivate, Unlock), their permissions, their sign-in history and "My Sales
 * Team". The old Reset Password popup set a password for the person; the new platform
 * emails them a link to choose one themselves.
 */
export function UserEditPage() {
  const { userId = "" } = useParams();
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const access = useClassicAccess();
  const confirm = useConfirm();
  const action = useAdminAction();
  const canChange = access.canWrite("organization.people") || access.canManage;

  const user = useQuery({
    queryKey: [...usersKey(tenantId), userId],
    queryFn: async () => {
      const [people, accounts] = await Promise.all([fetchPeople(tenantId), fetchAccounts(tenantId).catch(() => [])]);
      const member = people.members.find((item) => item.user_id === userId);
      if (!member) throw new Error("This user is not in the organization.");
      return { member, account: accounts.find((item) => item.user_id === userId) ?? null, row: userRows([member], accounts)[0]! };
    },
  });
  const roles = useQuery({ queryKey: ["classic", "admin", "roles", tenantId], queryFn: () => fetchRoles(tenantId) });
  const [role, setRole] = useState("");
  useEffect(() => {
    if (user.data) setRole(user.data.member.role);
  }, [user.data]);

  const profileKey = ["classic", "admin", "member-profile", tenantId, userId];
  const saved = useQuery({ queryKey: profileKey, queryFn: () => fetchMemberProfile(tenantId, userId), retry: false, enabled: canChange });
  const options = useStaffProfileOptions(tenantId, { full: false });
  const [profile, setProfile] = useState<StaffProfile | null>(null);
  const [phoneError, setPhoneError] = useState<string>();
  useEffect(() => {
    if (saved.data) setProfile(saved.data);
  }, [saved.data]);
  const setField = <K extends keyof StaffProfile>(key: K) => (value: StaffProfile[K]) =>
    setProfile((before) => ({ ...(before ?? emptyStaffProfile()), [key]: value }));
  const profileLocked = !canChange || !saved.isSuccess;
  const profileHint = canChange && saved.isError ? "The work profile could not be loaded." : undefined;
  const profileChanged = !!profile && !!saved.data && JSON.stringify(profile) !== JSON.stringify(saved.data);

  const refresh = [usersKey(tenantId)];
  const member = user.data?.member;

  const update = async () => {
    if (profile?.phone && !/^\D*1?\D*(\d\D*){10}$/.test(profile.phone)) {
      setPhoneError("Enter a 10 digit phone number");
      return;
    }
    setPhoneError(undefined);
    await action.run(
      async () => {
        if (member && role !== member.role) await changeMemberRole(tenantId, userId, role);
        if (profile && profileChanged) await saveMemberProfile(tenantId, userId, profile);
      },
      "User updated successfully.",
      { refresh: [...refresh, profileKey] },
    );
  };
  const account = user.data?.account;
  const active = account?.status !== "deactivated";

  const details = member ? (
    <Card title="Personal Information">
      <FormGrid>
        <TextField label="Name" value={member.full_name} readOnly />
        <TextField label="Email" value={member.email} readOnly />
        <TextField label="User Name" value={member.email} readOnly />
        <SelectField
          label="Role"
          required
          options={roleChoices(roles.data ?? [])}
          value={role}
          disabled={!canChange || member.is_you}
          hint={member.is_you ? "You cannot change your own role." : undefined}
          onChange={(event) => setRole(event.target.value)}
        />
        <TextField label="Status" value={active ? "Active" : "Inactive"} readOnly />
        <TextField label="Last Seen" value={formatDateTime(account?.last_signed_in_at)} readOnly />
        <TextField label="Two-step sign-in" value={account?.two_step ? "Yes" : "No"} readOnly />
        <TextField
          label="Phone"
          placeholder="xxx-xxx-xxxx"
          value={profile?.phone ?? ""}
          error={phoneError}
          disabled={profileLocked}
          hint={profileHint}
          onChange={(event) => setField("phone")(event.target.value)}
        />
        <SelectField
          label="Branch Office"
          placeholder="Select"
          value={profile?.branch_id ?? ""}
          disabled={profileLocked}
          options={withSaved(options.branches, profile?.branch_id)}
          onChange={(event) => setField("branch_id")(event.target.value || null)}
        />
        <SelectField
          label="Timezone"
          placeholder="Select"
          value={profile?.time_zone ?? ""}
          disabled={profileLocked}
          options={withSaved(ZONE_OPTIONS, profile?.time_zone)}
          onChange={(event) => setField("time_zone")(event.target.value)}
        />
        <SelectField
          label="User Type"
          placeholder="Select"
          value={profile?.user_type ?? ""}
          disabled={profileLocked}
          options={options.userTypes}
          onChange={(event) => setField("user_type")(event.target.value)}
        />
        <SelectField
          label="Warehouse"
          placeholder="Select"
          value={profile?.warehouse_id ?? ""}
          disabled={profileLocked}
          options={withSaved(options.warehouses, profile?.warehouse_id)}
          onChange={(event) => setField("warehouse_id")(event.target.value || null)}
        />
      </FormGrid>
      {canChange ? (
        <div className="ca-admin-actions">
          <button type="button" className="cc-btn" disabled={action.busy || (role === member.role && !profileChanged)} onClick={() => void update()}>
            Update
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => navigate(`${ADMIN_BASE}/users`)}>
            Cancel
          </button>
        </div>
      ) : null}
    </Card>
  ) : null;

  return (
    <div className="ca-admin-page">
      <LoadState loading={user.isPending} error={user.error} onRetry={() => void user.refetch()}>
        {member ? (
          <>
            <div className="cc-headcard">
              <span className="cc-headcard-name">{member.full_name || member.email}</span>
              <StatusChip status={active ? "Active" : "Inactive"} />
              {account?.locked ? <StatusChip status="Locked" tone="error" /> : null}
              {canChange && !member.is_you ? (
                <GridButtons>
                  <button
                    type="button"
                    className="cc-btn cc-btn-stroked"
                    disabled={action.busy}
                    onClick={() => void action.run(() => sendResetLink(tenantId, userId), "A link to reset the password was emailed to the user.")}
                  >
                    Reset Password
                  </button>
                  {account?.locked ? (
                    <button
                      type="button"
                      className="cc-btn cc-btn-stroked"
                      disabled={action.busy}
                      onClick={() => void action.run(() => unlockAccount(tenantId, userId), "User unlocked.", { refresh })}
                    >
                      Unlock
                    </button>
                  ) : null}
                  <button
                    type="button"
                    className="cc-btn cc-btn-stroked"
                    disabled={action.busy}
                    onClick={async () => {
                      if (await confirm({ message: `${active ? "Deactivate" : "Activate"} ${member.full_name || member.email}?`, danger: active }))
                        await action.run(() => setAccountActive(tenantId, userId, !active), active ? "User deactivated." : "User activated.", { refresh });
                    }}
                  >
                    {active ? "Deactivate" : "Activate"}
                  </button>
                  <button
                    type="button"
                    className="cc-btn cc-btn-warn"
                    disabled={action.busy}
                    onClick={async () => {
                      if (await confirm({ message: `Remove ${member.full_name || member.email} from the organization?`, danger: true }))
                        await action.run(() => removeMember(tenantId, userId), "User removed.", {
                          refresh,
                          after: () => navigate(`${ADMIN_BASE}/users`),
                        });
                    }}
                  >
                    Remove
                  </button>
                </GridButtons>
              ) : null}
            </div>
            <Tabs
              label="User"
              items={[
                { id: "info", label: "User", content: details },
                { id: "permission", label: "Permission", content: <Permissions userId={userId} canChange={canChange} /> },
                { id: "audit", label: "User Login Audit", content: <Activity userId={userId} /> },
                { id: "team", label: "My Sales Team", content: <SalesTeam userId={userId} /> },
              ]}
            />
          </>
        ) : null}
      </LoadState>
    </div>
  );
}

const LEVELS = [
  { value: "", label: "Follow role" },
  { value: "deny", label: "No access" },
  { value: "read", label: "Read" },
  { value: "write", label: "Write" },
];

interface PermissionRow extends FunctionalityAccess {
  feature: string;
}

function Permissions({ userId, canChange }: { userId: string; canChange: boolean }) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const key = ["classic", "admin", "person-access", tenantId, userId];
  const sheet = useQuery({ queryKey: key, queryFn: () => fetchPersonAccess(tenantId, userId) });
  const rows: PermissionRow[] = (sheet.data?.features ?? []).flatMap((feature) =>
    feature.functionalities.map((item) => ({ ...item, feature: feature.name })),
  );
  const locked = sheet.data?.locked ?? "";
  const columns: GridColumn<PermissionRow>[] = [
    { id: "feature", header: "Feature" },
    { id: "name", header: "Functionality" },
    { id: "from_role", header: "From Role" },
    {
      id: "on_person",
      header: "On User",
      value: (row) => row.on_person ?? "",
      cell: (row) =>
        canChange && !locked ? (
          <select
            aria-label={`${row.name} for this user`}
            value={row.on_person ?? ""}
            disabled={action.busy}
            onChange={(event) =>
              void action.run(
                () => setPersonLevel(tenantId, userId, row.code, (event.target.value || null) as PermissionLevel | null),
                "Permission saved.",
                { refresh: [key] },
              )
            }
          >
            {LEVELS.map((level) => (
              <option key={level.value} value={level.value}>
                {level.label}
              </option>
            ))}
          </select>
        ) : (
          (row.on_person ?? "")
        ),
    },
    { id: "effective", header: "Access" },
  ];
  return (
    <LoadState loading={sheet.isPending} error={sheet.error}>
      {locked ? <div className="cc-alert" data-tone="info">{locked}</div> : null}
      <DataGrid label="Permissions" columns={columns} rows={rows} rowKey={(row) => row.code} defaultPageSize={100} />
    </LoadState>
  );
}

function Activity({ userId }: { userId: string }) {
  const tenantId = useTenantId();
  const entries = useQuery({ queryKey: ["classic", "admin", "activity", tenantId, userId], queryFn: () => fetchActivity(tenantId, userId) });
  const columns: GridColumn<ActivityEntry>[] = [
    { id: "at", header: "Date", value: (row) => row.at, cell: (row) => formatDateTime(row.at) },
    { id: "kind", header: "Type", value: (row) => (row.kind === "sign_in" ? "Sign in" : "Change") },
    { id: "label", header: "Description" },
    { id: "by_name", header: "Created By" },
  ];
  return (
    <LoadState loading={entries.isPending} error={entries.error}>
      <DataGrid label="User Login Audit" columns={columns} rows={entries.data ?? []} rowKey={(row) => `${row.at}-${row.label}`} />
    </LoadState>
  );
}

/** The old "My Sales Team" list: the teams the user belongs to or manages. */
function SalesTeam({ userId }: { userId: string }) {
  const tenantId = useTenantId();
  const teams = useQuery({ queryKey: ["classic", "admin", "teams", tenantId], queryFn: () => fetchTeams(tenantId) });
  const mine = (teams.data ?? []).filter(
    (team) => team.manager?.user_id === userId || team.members.some((member) => member.user_id === userId),
  );
  const columns: GridColumn<Team>[] = [
    { id: "name", header: "Team Name" },
    { id: "manager", header: "Reporting To", value: (row) => row.manager?.full_name ?? "" },
    { id: "members", header: "Members", value: (row) => row.members.length },
  ];
  return (
    <LoadState loading={teams.isPending} error={teams.error}>
      <DataGrid label="My Sales Team" columns={columns} rows={mine} rowKey={(row) => row.id} />
    </LoadState>
  );
}

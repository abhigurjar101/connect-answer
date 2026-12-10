import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useNavigate } from "react-router";

import {
  fetchAccounts,
  fetchPeople,
  fetchRoles,
  inviteMany,
  resendInvitation,
  revokeInvitation,
  type Account,
  type BulkInviteResult,
  type Invitation,
  type Member,
} from "../../../../features/workspace/api";
import { roleChoices } from "../../../../features/workspace/people";
import { readInvitations } from "../../../../features/workspace/spreadsheet";
import { DataGrid, Dialog, LoadState, StatusChip, Tabs, useClassicAccess, useConfirm, type GridColumn } from "../../../components";
import { messageOf } from "../../../../lib/api";
import "../admin.css";
import { ADMIN_BASE, GridButtons, formatDateTime, useAdminAction, useTenantId } from "../shared";

/**
 * The old "User & Permission" page: two tabs, the user list and the "User Login Audit".
 * A row opens the user (`users/:userId`); "Add User" opens the add page, which invites.
 * Invitations still waiting are listed under the users with Resend and Revoke.
 */

export interface UserRow {
  user_id: string;
  user_name: string;
  name: string;
  role: string;
  email: string;
  status: string;
  last_seen: string;
  created_on: string;
  locked: boolean;
}

export function userRows(members: Member[], accounts: Account[]): UserRow[] {
  const byId = new Map(accounts.map((account) => [account.user_id, account]));
  return members.map((member) => {
    const account = byId.get(member.user_id);
    return {
      user_id: member.user_id,
      user_name: member.email,
      name: member.full_name,
      role: member.role_label,
      email: member.email,
      status: account?.status === "deactivated" ? "Inactive" : "Active",
      last_seen: account?.last_signed_in_at ?? "",
      created_on: account?.created_at ?? "",
      locked: account?.locked ?? false,
    };
  });
}

export const usersKey = (tenantId: string) => ["classic", "admin", "users", tenantId];

function useUsers() {
  const tenantId = useTenantId();
  return useQuery({
    queryKey: usersKey(tenantId),
    queryFn: async () => {
      const [people, accounts] = await Promise.all([fetchPeople(tenantId), fetchAccounts(tenantId).catch(() => [] as Account[])]);
      return { rows: userRows(people.members, accounts), invitations: people.invitations, accounts };
    },
  });
}

function UserList() {
  const navigate = useNavigate();
  const access = useClassicAccess();
  const users = useUsers();
  const canChange = access.canWrite("organization.people") || access.canManage;
  const [importing, setImporting] = useState(false);
  const columns: GridColumn<UserRow>[] = [
    {
      id: "status",
      header: "Status",
      cell: (row) => <StatusChip status={row.status} />,
      filter: { options: [{ value: "Active", label: "Active" }, { value: "Inactive", label: "Inactive" }] },
      width: 110,
    },
    { id: "user_name", header: "User Name" },
    { id: "name", header: "Name" },
    { id: "role", header: "Role" },
    { id: "email", header: "Email" },
    { id: "created_on", header: "Created On", value: (row) => row.created_on, cell: (row) => formatDateTime(row.created_on) },
    { id: "last_seen", header: "Last Seen", value: (row) => row.last_seen, cell: (row) => formatDateTime(row.last_seen) },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) => (
        <button type="button" className="ca-admin-link" onClick={(event) => (event.stopPropagation(), navigate(`${ADMIN_BASE}/users/${row.user_id}`))}>
          Edit
        </button>
      ),
    },
  ];
  return (
    <LoadState loading={users.isPending} error={users.error} onRetry={() => void users.refetch()}>
      <DataGrid
        label="Users"
        columns={columns}
        rows={users.data?.rows ?? []}
        rowKey={(row) => row.user_id}
        onRowClick={(row) => navigate(`${ADMIN_BASE}/users/${row.user_id}`)}
        storageKey="admin-users"
        exportName="users"
        toolbar={
          canChange ? (
            <GridButtons>
              <button type="button" className="cc-btn" onClick={() => navigate(`${ADMIN_BASE}/users/addUser`)}>
                Add User
              </button>
              <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setImporting(true)}>
                Import Users
              </button>
            </GridButtons>
          ) : undefined
        }
      />
      {importing ? <ImportUsers onClose={() => setImporting(false)} /> : null}
      {users.data?.invitations.length ? <Invitations invitations={users.data.invitations} canChange={canChange} /> : null}
    </LoadState>
  );
}

function Invitations({ invitations, canChange }: { invitations: Invitation[]; canChange: boolean }) {
  const tenantId = useTenantId();
  const confirm = useConfirm();
  const action = useAdminAction();
  const columns: GridColumn<Invitation>[] = [
    { id: "email", header: "Email" },
    { id: "role_label", header: "Role" },
    { id: "state", header: "Status", cell: (row) => <StatusChip status={row.state} /> },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) =>
        canChange && row.state !== "accepted" && row.state !== "revoked" ? (
          <span className="ca-admin-buttons">
            <button
              type="button"
              className="ca-admin-link"
              disabled={action.busy}
              onClick={() => void action.run(() => resendInvitation(tenantId, row.id), "Invitation sent again.", { refresh: [usersKey(tenantId)] })}
            >
              Resend
            </button>
            <button
              type="button"
              className="ca-admin-link"
              disabled={action.busy}
              onClick={async () => {
                if (await confirm({ message: `Revoke the invitation to ${row.email}?`, danger: true }))
                  await action.run(() => revokeInvitation(tenantId, row.id), "Invitation revoked.", { refresh: [usersKey(tenantId)] });
              }}
            >
              Revoke
            </button>
          </span>
        ) : null,
    },
  ];
  return (
    <>
      <h3 className="ca-admin-section-title">Invitations</h3>
      <DataGrid label="Invitations" columns={columns} rows={invitations} rowKey={(row) => row.id} defaultPageSize={10} />
    </>
  );
}

function readFileText(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(typeof reader.result === "string" ? reader.result : "");
    reader.onerror = () => reject(reader.error ?? new Error("The file could not be read."));
    reader.readAsText(file);
  });
}

/** "Import Users": a CSV with an `email` column and an optional `role` column; each row is
 *  invited as on the Add User page. */
function ImportUsers({ onClose }: { onClose: () => void }) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const roles = useQuery({ queryKey: ["classic", "admin", "roles", tenantId], queryFn: () => fetchRoles(tenantId) });
  const [text, setText] = useState("");
  const [results, setResults] = useState<BulkInviteResult[]>();
  const read = useMemo(() => (text ? readInvitations(text, roleChoices(roles.data ?? [])) : null), [text, roles.data]);
  const ready = read && !read.error ? read.rows.filter((row) => !row.problem) : [];
  const problems = read && !read.error ? read.rows.filter((row) => row.problem) : [];

  const send = async () => {
    await action.run(() => inviteMany(tenantId, ready.map(({ email, role }) => ({ email, role }))), "", {
      refresh: [usersKey(tenantId)],
      after: (done) => setResults(done.results),
    });
  };

  return (
    <Dialog
      title="Import Users"
      onClose={onClose}
      actions={
        results ? (
          <button type="button" className="cc-btn" onClick={onClose}>
            Close
          </button>
        ) : (
          <>
            <button type="button" className="cc-btn" disabled={action.busy || ready.length === 0} onClick={() => void send()}>
              Invite {ready.length || ""}
            </button>
            <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
              Cancel
            </button>
          </>
        )
      }
    >
      {results ? (
        <ul className="ca-admin-list">
          {results.map((row) => (
            <li key={row.email}>
              {row.email}: {row.outcome}
              {row.message ? ` (${row.message})` : ""}
            </li>
          ))}
        </ul>
      ) : (
        <>
          <p className="cc-field-hint">A CSV file whose first row names the columns: &quot;email&quot; and, if you like, &quot;role&quot;. A blank role is Member.</p>
          <label className="cc-field">
            <span>File</span>
            <input
              type="file"
              accept=".csv,text/csv"
              aria-label="File"
              onChange={async (event) => {
                const file = event.target.files?.[0];
                setText(file ? await readFileText(file) : "");
              }}
            />
          </label>
          {read?.error ? (
            <div className="cc-alert" data-tone="error" role="alert">
              {read.error}
            </div>
          ) : null}
          {problems.length ? (
            <div className="cc-alert" data-tone="error" role="alert">
              {problems.map((row) => (
                <div key={row.line}>
                  Line {row.line}: {row.problem}
                </div>
              ))}
            </div>
          ) : null}
          {read && !read.error ? <p>{ready.length} to invite.</p> : null}
        </>
      )}
    </Dialog>
  );
}

/** The old "User Login Audit" tab: when each user last signed in. The API gives the last
 *  sign-in per account. The address it came from is not kept by design (sign-in events
 *  hold only a hash for throttling), so the Last Login Ip column says so. */
function LoginAudit() {
  const users = useUsers();
  const columns: GridColumn<UserRow>[] = [
    { id: "user_name", header: "User Name" },
    { id: "ip", header: "Last Login Ip", value: () => "Not recorded", sortable: false, filter: false },
    { id: "last_seen", header: "Last Login Attempt Date", value: (row) => row.last_seen, cell: (row) => formatDateTime(row.last_seen) },
    { id: "locked", header: "Locked", value: (row) => (row.locked ? "Yes" : "No") },
    { id: "status", header: "Status" },
  ];
  return (
    <LoadState loading={users.isPending} error={users.error ? new Error(messageOf(users.error)) : undefined}>
      <DataGrid label="User Login Audit" columns={columns} rows={users.data?.rows ?? []} rowKey={(row) => row.user_id} exportName="user-login-audit" />
    </LoadState>
  );
}

export function UsersPage() {
  return (
    <div className="ca-admin-page">
      <Tabs
        label="User & Permission"
        items={[
          { id: "userlist", label: "User & Permission", content: <UserList /> },
          { id: "useractivity", label: "User Login Audit", content: <LoginAudit /> },
        ]}
      />
    </div>
  );
}

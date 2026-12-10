import { useQuery } from "@tanstack/react-query";

import { fetchBiReports, fetchSmartenStatus, syncSmarten } from "../../../../features/reporting/api";
import { recordText } from "../../../../features/reference/records";
import { fetchPeople, type Member } from "../../../../features/workspace/api";
import { DataGrid, Tabs, useClassicAccess, type GridColumn } from "../../../components";
import "../admin.css";
import { GridButtons, useAdminAction, useTenantId } from "../shared";
import { RecordGrid, useRecords } from "./RecordGrid";

/**
 * The old "Business Intelligence" (Smarten) and "Power BI Config" setup pages. Their setup
 * (licenses, report groups, users, permissions, Power BI reports and groups) is kept as
 * setup record lists. Each page also asks the vendor port whether the owner's account is
 * connected and shows the API's own "not set up" answer when it is not.
 */

const OWNER = "reporting";

function usePeople() {
  const tenantId = useTenantId();
  const people = useQuery({ queryKey: ["classic", "admin", "people", tenantId], queryFn: () => fetchPeople(tenantId), retry: false });
  const members = people.data?.members ?? [];
  return { members, options: members.map((member) => ({ value: member.user_id, label: member.full_name || member.email })) };
}

/** The Smarten port's answer: connected, or why not. */
function SmartenNote() {
  const tenantId = useTenantId();
  const status = useQuery({ queryKey: ["classic", "admin", "smarten-status", tenantId], queryFn: () => fetchSmartenStatus(tenantId), retry: false });
  if (!status.data) return null;
  return (
    <div className="cc-alert" data-tone={status.data.set_up ? "success" : "info"} role="note">
      {status.data.set_up ? "Smarten is connected." : status.data.needs_owner_account}
    </div>
  );
}

/** The Power BI port's answer: the reports in the owner's workspace, or "not set up". */
function usePowerBi() {
  const tenantId = useTenantId();
  return useQuery({ queryKey: ["classic", "admin", "powerbi-reports", tenantId], queryFn: () => fetchBiReports(tenantId), retry: false });
}

function PowerBiNote() {
  const reports = usePowerBi();
  if (!reports.data) return null;
  return (
    <div className="cc-alert" data-tone={reports.data.set_up ? "success" : "info"} role="note">
      {reports.data.set_up
        ? `Power BI is connected: ${reports.data.reports.length} reports in the workspace. Reports also live under Report > CA Report.`
        : "Power BI is not set up. It needs the owner's Power BI account; this setup is kept until it is connected."}
    </div>
  );
}

const groupOptions = (records: ReturnType<typeof useRecords>, field: string) =>
  (records.data?.records ?? []).map((record) => ({ value: record.id, label: recordText(record.values[field]) }));

export function TenantLicensePage() {
  return (
    <div className="ca-admin-page">
      <SmartenNote />
      <Tabs
        label="Tenant License Information"
        items={[
          {
            id: "license",
            label: "Tenant License Information",
            content: (
              <RecordGrid
                owner={OWNER}
                listKey="smarten_licenses"
                label="Tenant license"
                columns={["Status", "Tenant Name", "License Key", "Users", "Valid Till", "Action"]}
                addLabel="Add Tenant"
              />
            ),
          },
          { id: "sync", label: "User Sync", content: <UserSync /> },
        ]}
      />
    </div>
  );
}

/** User Sync: the organization's people, sent to Smarten (the API answers "not set up"
 *  until Smarten is connected). */
function UserSync() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const action = useAdminAction();
  const { members } = usePeople();
  const users = useRecords(OWNER, "smarten_users");
  const inSmarten = new Set((users.data?.records ?? []).map((record) => String(record.values.user ?? "")));
  const columns: GridColumn<Member>[] = [
    { id: "full_name", header: "Person Name", value: (row) => row.full_name || row.email },
    { id: "email", header: "Username" },
    { id: "tfa", header: "TFA User", value: (row) => (inSmarten.has(row.user_id) ? "Yes" : "No") },
  ];
  return (
    <DataGrid
      label="User sync"
      columns={columns}
      rows={members}
      rowKey={(row) => row.user_id}
      toolbar={
        access.canWrite("reporting.see") ? (
          <GridButtons>
            <button
              type="button"
              className="cc-btn"
              disabled={!members.length || action.busy}
              onClick={() =>
                void action.run(
                  () =>
                    syncSmarten(
                      tenantId,
                      members.filter((member) => inSmarten.has(member.user_id)).map((member) => ({ user_id: member.user_id, username: member.email, name: member.full_name })),
                    ),
                  "Users sent to Smarten.",
                )
              }
            >
              Sync Users
            </button>
          </GridButtons>
        ) : undefined
      }
    />
  );
}

export function ReportGroupPage() {
  return (
    <div className="ca-admin-page">
      <SmartenNote />
      <RecordGrid
        owner={OWNER}
        listKey="smarten_report_groups"
        label="Report groups"
        columns={["Status", "Name", "Description", "Seq No", "Action"]}
        addLabel="Add Report Group"
      />
    </div>
  );
}

export function SmartenUsersPage() {
  const { options } = usePeople();
  return (
    <div className="ca-admin-page">
      <SmartenNote />
      <RecordGrid
        owner={OWNER}
        listKey="smarten_users"
        label="BI users"
        columns={[{ header: "Users", field: "user" }, "BI User Type", "BI Roles", "Action"]}
        addLabel="Add User"
        options={{ user: options }}
      />
    </div>
  );
}

export function GroupPermissionPage() {
  const { options } = usePeople();
  const groups = useRecords(OWNER, "smarten_report_groups");
  const permissions = useRecords(OWNER, "smarten_group_permissions");
  const groupChoices = groupOptions(groups, "name");
  const names = new Map(options.map((option) => [option.value, option.label]));
  const byGroup = (groups.data?.records ?? []).map((group) => ({
    id: group.id,
    name: recordText(group.values.name),
    description: recordText(group.values.description),
    users: (permissions.data?.records ?? [])
      .filter((row) => Array.isArray(row.values.report_groups) && row.values.report_groups.includes(group.id))
      .map((row) => names.get(String(row.values.user)) ?? String(row.values.user))
      .join(", "),
  }));
  const groupColumns: GridColumn<(typeof byGroup)[number]>[] = [
    { id: "name", header: "Report Groups" },
    { id: "description", header: "Description" },
    { id: "users", header: "Users" },
  ];
  return (
    <div className="ca-admin-page">
      <SmartenNote />
      <Tabs
        label="Report Group Permission"
        items={[
          {
            id: "user",
            label: "By User",
            content: (
              <RecordGrid
                owner={OWNER}
                listKey="smarten_group_permissions"
                label="Report group permission by user"
                columns={["User", "Report Groups", "Action"]}
                addLabel="Add Permission"
                options={{ user: options, report_groups: groupChoices }}
              />
            ),
          },
          {
            id: "group",
            label: "By Report Group",
            content: <DataGrid label="Report group permission by group" columns={groupColumns} rows={byGroup} rowKey={(row) => row.id} />,
          },
        ]}
      />
    </div>
  );
}

export function ObjectPermissionPage() {
  const groups = useRecords(OWNER, "smarten_report_groups");
  return (
    <div className="ca-admin-page">
      <SmartenNote />
      <RecordGrid
        owner={OWNER}
        listKey="smarten_object_permissions"
        label="Object permissions"
        columns={["Type", "Name", "Report Groups", "Dataset", "Folder Path", "Action"]}
        addLabel="Add Object Permission"
        options={{ report_groups: groupOptions(groups, "name") }}
      />
    </div>
  );
}

export function DataPermissionPage() {
  const { options } = usePeople();
  return (
    <div className="ca-admin-page">
      <SmartenNote />
      <RecordGrid
        owner={OWNER}
        listKey="smarten_data_permissions"
        label="Data permissions"
        columns={["Users", "Data Set", "Column", "Operation", "Value", "Action"]}
        addLabel="Add Data Permission"
        options={{ users: options }}
      />
    </div>
  );
}

export function PowerBiReportPage() {
  const reports = usePowerBi();
  const names = new Map((reports.data?.reports ?? []).map((report) => [report.report_id, report.name]));
  return (
    <div className="ca-admin-page">
      <PowerBiNote />
      <RecordGrid
        owner={OWNER}
        listKey="powerbi_reports"
        label="Power BI reports"
        columns={["Status", "Report Name", "Kind", { header: "Report Id", field: "report_id" }, "Created On", "Action"]}
        addLabel="Add Power BI Report"
        labels={{ report_id: names }}
      />
    </div>
  );
}

export function PowerBiGroupPage() {
  const reports = useRecords(OWNER, "powerbi_reports");
  return (
    <div className="ca-admin-page">
      <PowerBiNote />
      <RecordGrid
        owner={OWNER}
        listKey="powerbi_groups"
        label="Power BI report groups"
        columns={["Status", "Report Group", "Description", "Reports", "Created On", "Action"]}
        addLabel="Add Power BI Report Group"
        options={{ reports: groupOptions(reports, "report_name") }}
      />
    </div>
  );
}

export function PowerBiAssignUserPage() {
  const { options } = usePeople();
  const groups = useRecords(OWNER, "powerbi_groups");
  return (
    <div className="ca-admin-page">
      <PowerBiNote />
      <RecordGrid
        owner={OWNER}
        listKey="powerbi_users"
        label="Power BI users"
        columns={["User", "Role", "Report Group", "Action"]}
        addLabel="Assign User"
        options={{ user: options, report_group: groupOptions(groups, "report_group") }}
      />
    </div>
  );
}

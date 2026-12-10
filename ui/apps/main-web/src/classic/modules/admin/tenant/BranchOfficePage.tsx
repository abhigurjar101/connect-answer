import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router";

import { fetchSchedules } from "../../../../features/billing/api";
import { fetchBranchChoices, fetchBranches, setBranchActive, type Branch, type Choice } from "../../../../features/workspace/api";
import { DataGrid, LoadState, StatusChip, useClassicAccess, useConfirm, type GridColumn } from "../../../components";
import "../admin.css";
import { ADMIN_BASE, GridButtons, activeLabel, useAdminAction, useTenantId } from "../shared";

export const branchesKey = (tenantId: string) => ["classic", "admin", "branches", tenantId];

const phoneText = (digits: string) => (/^\d{10}$/.test(digits) ? `${digits.slice(0, 3)}-${digits.slice(3, 6)}-${digits.slice(6)}` : digits);

const choiceLabel = (choices: Choice[] | undefined, value: string | undefined) =>
  value ? (choices?.find((choice) => choice.value === value)?.label ?? value) : "";

/**
 * The old "Branch Office" list: Status, Branch Name, Company, Legacy Id, Fee Schedule,
 * Facility Contract Type, Tax ID, NPI, Branch No, the address, Taxonomy Code, Fax, Phone and
 * Email. A row opens the branch (`branch-office/:branchId`, "new" to add one).
 */
export function BranchOfficePage() {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const access = useClassicAccess();
  const confirm = useConfirm();
  const action = useAdminAction();
  const branches = useQuery({ queryKey: branchesKey(tenantId), queryFn: () => fetchBranches(tenantId) });
  const choices = useQuery({ queryKey: ["classic", "admin", "branch-choices", tenantId], queryFn: () => fetchBranchChoices(tenantId), retry: false });
  const schedules = useQuery({
    queryKey: ["classic", "admin", "branch-fee-schedules", tenantId],
    queryFn: () => fetchSchedules(tenantId, { limit: 200 }),
    retry: false,
  });
  const scheduleName = (id: string | null | undefined) => (id ? (schedules.data?.rows.find((row) => row.id === id)?.name ?? "") : "");
  const canChange = access.canWrite("organization.setup") || access.canManage;
  const open = (id: string) => navigate(`${ADMIN_BASE}/branch-office/${id}`);

  const columns: GridColumn<Branch>[] = [
    {
      id: "status",
      header: "Status",
      value: (row) => activeLabel(row.active),
      cell: (row) => <StatusChip status={activeLabel(row.active)} />,
      filter: { options: [{ value: "Active", label: "Active" }, { value: "Inactive", label: "Inactive" }] },
      width: 110,
    },
    { id: "name", header: "Branch Name", cell: (row) => <>{row.name}{row.default_billing ? " (Default)" : ""}</> },
    { id: "company", header: "Company", value: (row) => row.details?.company ?? "" },
    { id: "legacy", header: "Legacy Id", value: (row) => row.details?.legacy_reference ?? "", hidden: true },
    { id: "fee", header: "Fee Schedule", value: (row) => scheduleName(row.details?.fee_schedule_id), hidden: true },
    {
      id: "contract",
      header: "Facility Contract Type",
      value: (row) => choiceLabel(choices.data?.contract_types, row.details?.facility_contract_type),
      hidden: true,
    },
    { id: "tax", header: "Tax ID", value: (row) => (row.tax_id_last4 ? `***-**${row.tax_id_last4}` : "") },
    { id: "npi", header: "NPI" },
    { id: "branch_no", header: "Branch No", value: (row) => row.details?.branch_no ?? "", hidden: true },
    { id: "line1", header: "Address 1", value: (row) => row.address.line1 },
    { id: "line2", header: "Address 2", value: (row) => row.address.line2, hidden: true },
    { id: "city", header: "City", value: (row) => row.address.city },
    { id: "state", header: "State", value: (row) => row.address.state },
    { id: "zip", header: "Zip", value: (row) => row.address.postal_code },
    { id: "taxonomy_code", header: "Taxonomy Code" },
    { id: "fax", header: "Fax", value: (row) => phoneText(row.details?.fax ?? ""), hidden: true },
    { id: "phone", header: "Phone" },
    { id: "email", header: "Email", value: (row) => row.details?.email ?? "", hidden: true },
    {
      id: "action",
      header: "Action",
      filter: false,
      sortable: false,
      value: () => "",
      cell: (row) =>
        canChange ? (
          <button
            type="button"
            className="ca-admin-link"
            onClick={async (event) => {
              event.stopPropagation();
              if (await confirm({ message: `${row.active ? "Deactivate" : "Activate"} the branch ${row.name}?`, danger: row.active }))
                await action.run(() => setBranchActive(tenantId, row.id, !row.active), "Branch Office updated successfully.", {
                  refresh: [branchesKey(tenantId)],
                });
            }}
          >
            {row.active ? "Deactivate" : "Activate"}
          </button>
        ) : null,
    },
  ];

  return (
    <div className="ca-admin-page">
      <LoadState loading={branches.isPending} error={branches.error} onRetry={() => void branches.refetch()}>
        <DataGrid
          label="Branch Office"
          columns={columns}
          rows={branches.data ?? []}
          rowKey={(row) => row.id}
          onRowClick={(row) => open(row.id)}
          storageKey="admin-branches"
          exportName="branch-offices"
          toolbar={
            canChange ? (
              <GridButtons>
                <button type="button" className="cc-btn" onClick={() => open("new")}>
                  Add Branch Office
                </button>
              </GridButtons>
            ) : undefined
          }
        />
      </LoadState>
    </div>
  );
}

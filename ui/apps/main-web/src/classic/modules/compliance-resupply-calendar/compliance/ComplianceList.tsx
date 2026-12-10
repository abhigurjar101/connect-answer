import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { messageOf } from "../../../../lib/api";
import { applyQuery, DataGrid, useClassicHeader, useGridQuery, type GridColumn } from "../../../components";
import { ComplianceHeaderActions } from "./ComplianceHeader";
import { useWarehouses } from "../calendar/shared";
import {
  bucketById,
  COMPLIANCE_BASE,
  fetchBucketDevices,
  filterQuery,
  filtersFrom,
  fmtDate,
  fmtDateTime,
  STATUS_LABEL,
  useBranchNames,
  useDeviceFacts,
  useDeviceRecords,
  usePeopleNames,
} from "./data";
import { DeviceStatusChip, devicePath, OrderNumber, PatientLink, toRows, type ComplianceRow } from "./rows";
import "./compliance.css";

/**
 * The old compliance list: a bucket's patients in the server-side grid, with the old
 * columns in the old order (most hidden until chosen in the column chooser). The API pages
 * the devices; sorting and the floating filters work on the page shown. The insurance,
 * technician, delivery window, newest note and days of use come from the device facts, and
 * so do the order's Facility, Marketing Rep, Referral Source and STAT (its details, kept by
 * the orders module); the dashboard filter in the address narrows the list.
 */
export function ComplianceList() {
  const { bucketId = "all" } = useParams();
  const bucket = bucketById(bucketId);
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const people = usePeopleNames();
  const branches = useBranchNames();
  const { query, onQueryChange } = useGridQuery();
  const [searchParams] = useSearchParams();
  const filters = useMemo(() => filtersFrom(searchParams), [searchParams]);
  const page = useQuery({
    queryKey: ["classic", "compliance", "list", tenant.id, bucketId, query.offset, query.limit, filters],
    enabled: Boolean(bucket),
    retry: false,
    queryFn: () => fetchBucketDevices(tenant.id, bucket!, { offset: query.offset, limit: query.limit, filters }),
  });
  const records = useDeviceRecords(page.data?.rows ?? []);
  const facts = useDeviceFacts(page.data?.rows ?? []);
  const warehouses = useWarehouses();
  const warehouseName = (id: string | null | undefined) => warehouses.find((item) => item.id === id)?.name ?? "";
  const fact = (row: ComplianceRow) => facts.get(row.id);
  const rows = useMemo(() => toRows(page.data?.rows ?? [], records.contacts, records.orders), [page.data, records.contacts, records.orders]);

  const header = useMemo(
    () => ({
      title: bucket?.label ?? "Compliance List",
      actions: (
        <>
          <Link className="cc-btn" to={`${COMPLIANCE_BASE}/patientComplianceDashboard/${bucketId}${filterQuery(filters)}`}>
            List View
          </Link>
          <ComplianceHeaderActions bucketId={bucketId} />
        </>
      ),
    }),
    [bucket?.label, bucketId, filters],
  );
  useClassicHeader(header);

  const columns: GridColumn<ComplianceRow>[] = [
    { id: "patientNm", header: "Patient Name", width: 160, value: (row) => row.patient, cell: (row) => <PatientLink row={row} bucketId={bucketId} /> },
    { id: "orderNo", header: "Order #", width: 120, value: (row) => row.order?.number ?? "", cell: (row) => <OrderNumber row={row} /> },
    { id: "orderType", header: "Order Type", width: 140, value: (row) => row.order?.order_type ?? "" },
    { id: "priInsuranceNm", header: "Primary Insurance", width: 140, value: (row) => fact(row)?.primary_payer ?? "" },
    { id: "secondaryInsurance", header: "Secondary Insurance", hidden: true, value: (row) => fact(row)?.secondary_payer ?? "" },
    { id: "currWorkflowDsc", header: "Workflow Status", hidden: true, value: (row) => STATUS_LABEL[row.device.status] ?? row.device.status, cell: (row) => <DeviceStatusChip status={row.device.status} /> },
    { id: "assignedEmpName", header: "Assigned To", width: 120, value: (row) => people.name(row.order?.assignee_id) },
    { id: "orderOwner", header: "Order Owner", width: 160, value: (row) => people.name(row.order?.created_by) },
    { id: "orderBranch", header: "Order Branch", hidden: true, value: (row) => branches.name(row.order?.branch_id) },
    { id: "orderingPhysicianNm", header: "Ordering Doctor", width: 180, value: (row) => row.order?.prescriber_name ?? "" },
    { id: "facilityNm", header: "Facility", hidden: true, value: (row) => fact(row)?.facility ?? "" },
    { id: "marketingRep", header: "Marketing Rep", hidden: true, value: (row) => people.name(fact(row)?.marketing_rep_id) },
    { id: "referralSource", header: "Referral Source", hidden: true, value: (row) => fact(row)?.referral_source ?? "" },
    { id: "isStat", header: "STAT", hidden: true, value: (row) => fact(row)?.stat ?? "" },
    {
      id: "action",
      header: "Action",
      width: 136,
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) => (
        <Link className="cc-btn cc-btn-stroked" to={devicePath(bucketId, row.id, "internalNotes")} onClick={(event) => event.stopPropagation()}>
          Notes
        </Link>
      ),
    },
    { id: "daysOutstanding", header: "Days Outstanding", width: 120, align: "right", value: (row) => row.days },
    { id: "lastComment", header: "Last Comment", width: 200, value: (row) => fact(row)?.last_note ?? "" },
    { id: "patientDOB", header: "Patient DOB", hidden: true, value: (row) => fmtDate(row.contact?.dob) },
    { id: "orderLegacyId", header: "Order Legacy Id", hidden: true, value: (row) => row.order?.external_id ?? "" },
    { id: "dtNeeded", header: "Date Needed", hidden: true, value: (row) => fmtDate(row.order?.needed_date) },
    { id: "scheduleStartDt", header: "Schedule Start Date", hidden: true, value: (row) => fmtDateTime(fact(row)?.schedule_start) },
    { id: "scheduleEndDt", header: "Schedule End Date", hidden: true, value: (row) => fmtDateTime(fact(row)?.schedule_end) },
    { id: "branchOfficeNm", header: "Patient Branch", hidden: true, value: (row) => branches.name(row.device.branch_id) },
    { id: "technicianNm", header: "Delivery Technician", hidden: true, value: (row) => fact(row)?.technician ?? "" },
    { id: "totalDays", header: "Total Days", hidden: true, align: "right", value: (row) => fact(row)?.usage_days ?? "" },
    { id: "orderCreatedDt", header: "Created On", hidden: true, value: (row) => fmtDateTime(row.order?.created_at) },
    { id: "warehouse", header: "Warehouse", hidden: true, value: (row) => warehouseName(row.order?.warehouse_id ?? fact(row)?.warehouse_id) },
    { id: "patientPhoneNo", header: "Phone#", hidden: true, value: (row) => row.contact?.phone ?? "" },
    { id: "patientMobileNo", header: "Cell Phone#", hidden: true, value: (row) => row.contact?.mobile ?? "" },
    { id: "patientWorkPhone", header: "Work Phone#", hidden: true, value: (row) => row.contact?.work_phone ?? "" },
    { id: "orderSetupDt", header: "Setup Date", hidden: true, value: (row) => fmtDate(row.device.setup_on) },
  ];

  if (!bucket) return <div className="cc-alert" data-tone="error">This bucket does not exist.</div>;
  // The API pages; sorting and filters apply to the page shown.
  const shown = applyQuery(rows, columns, { ...query, offset: 0, limit: rows.length || 1 }).rows;
  return (
    <div className="cc-card" style={{ padding: 12 }}>
      <DataGrid
        label={`${bucket.label} compliance list`}
        columns={columns}
        rows={shown}
        total={page.data?.total}
        query={query}
        onQueryChange={onQueryChange}
        loading={page.isPending}
        error={page.error ? messageOf(page.error) : undefined}
        rowKey={(row) => row.id}
        onRowClick={(row) => void navigate(devicePath(bucketId, row.id))}
        storageKey={`compliance-list-${bucketId}`}
        exportName={`compliance-${bucket.label}`}
      />
    </div>
  );
}

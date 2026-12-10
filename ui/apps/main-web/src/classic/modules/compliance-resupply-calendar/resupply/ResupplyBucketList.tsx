import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchCycles, type Cycle } from "../../../../features/resupply/api";
import { messageOf } from "../../../../lib/api";
import {
  Card,
  DataGrid,
  useClassicAccess,
  useClassicHeader,
  useGridQuery,
  type GridColumn,
} from "../../../components";
import {
  addDaysIso,
  BUCKETS,
  bucketOf,
  bucketPath,
  branchName,
  dateText,
  dateTimeText,
  daysOutstanding,
  managementPath,
  patientName,
  shortId,
  todayIso,
  useBranches,
  useContacts,
  usePatientFacts,
  usePeople,
  usePrograms,
} from "./shared";
import "./resupply.css";


/**
 * The old resupply bucket grid (`buckets/:bucketTypeCd`): the resupply orders of one
 * workflow step, read a page at a time from the API. Without a bucket it lists every
 * cycle still in hand. Patient Name opens the patient; Resupply Order No opens the order's
 * Contact Patient screen.
 */
export function ResupplyBucketList() {
  const { bucketTypeCd = "" } = useParams();
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const access = useClassicAccess();
  const canOpen = access.can("resupply.see");
  const bucket = bucketOf(bucketTypeCd);
  const { query, onQueryChange } = useGridQuery();
  const today = todayIso();
  const programs = usePrograms();
  const branches = useBranches();

  const search = {
    status: bucket?.status ?? "live",
    q: query.filters.patientName || undefined,
    due_to: bucket?.dueWithin ? addDaysIso(today, bucket.dueWithin) : undefined,
    offset: query.offset,
    limit: query.limit,
  };
  const page = useQuery({
    queryKey: ["classic", "resupply", "bucket", tenant.id, search],
    retry: false,
    queryFn: () => fetchCycles(tenant.id, search),
  });
  const rows = page.data?.rows ?? [];
  const contacts = useContacts(rows.map((row) => row.contact_id));
  const facts = usePatientFacts(rows.map((row) => row.contact_id));
  const people = usePeople();

  const header = useMemo(
    () => ({
      title: bucket?.label ?? "Resupply Bucket",
      actions: (
        <select
          className="rs-bucket-select"
          aria-label="Go to bucket"
          value={bucket?.id ?? ""}
          onChange={(event) => void navigate(event.target.value ? bucketPath(event.target.value) : `/classic/resupply/buckets`)}
        >
          <option value="">All open buckets</option>
          {BUCKETS.map((item) => (
            <option key={item.id} value={item.id}>
              {item.label}
            </option>
          ))}
        </select>
      ),
    }),
    [bucket, navigate],
  );
  useClassicHeader(header);

  const columns: GridColumn<Cycle>[] = [
    { id: "patientId", header: "Patient Id", sortable: false, filter: false, value: (row) => shortId(row.contact_id) },
    {
      id: "patientName",
      header: "Patient Name",
      sortable: false,
      value: (row) => patientName(contacts.get(row.contact_id)),
      cell: (row) => (
        <Link to={`/classic/dashboard/user/patientManagement/${row.contact_id}`}>
          {patientName(contacts.get(row.contact_id)) || "Patient"}
        </Link>
      ),
    },
    {
      id: "resupplyOrderNumber",
      header: "Resupply Order No",
      sortable: false,
      filter: false,
      value: (row) => shortId(row.id),
      cell: (row) =>
        canOpen ? <Link to={managementPath(row.contact_id, row.id)}>{shortId(row.id)}</Link> : shortId(row.id),
    },
    { id: "orderType", header: "Order Type", sortable: false, filter: false, value: (row) => programs.orderType(row.program_id) },
    { id: "assignedToName", header: "Assigned To", sortable: false, filter: false, value: (row) => people.name(row.assignee_id) },
    {
      id: "numberOfContacts",
      header: "# of Contacts",
      sortable: false,
      filter: false,
      value: (row) => (row.attempts > 0 ? row.attempts : ""),
    },
    { id: "dateNeeded", header: "Date Needed", sortable: false, filter: false, value: (row) => dateText(row.due_on) },
    {
      id: "daysOutstanding",
      header: "Days Outstanding",
      sortable: false,
      filter: false,
      width: 120,
      value: (row) => daysOutstanding(row.due_on, today) ?? "",
    },
    { id: "insuranceProviderName", header: "Insurance", sortable: false, filter: false, value: (row) => facts.get(row.contact_id)?.insurance ?? "" },
    { id: "eligibilityStatus", header: "Eligibility Status", sortable: false, filter: false, value: (row) => facts.get(row.contact_id)?.eligibility ?? "" },
    { id: "lastOrderDate", header: "Last Order Date", sortable: false, filter: false, value: (row) => dateText(facts.get(row.contact_id)?.lastOrderDate) },
    { id: "ownerName", header: "Order Owner", sortable: false, filter: false, value: (row) => people.name(row.owner_id) },
    { id: "createdDate", header: "Created On", sortable: false, filter: false, value: (row) => dateTimeText(row.created_at) },
    { id: "orderingDoctorName", header: "Ordering Doctor", sortable: false, filter: false, value: (row) => facts.get(row.contact_id)?.orderingDoctor ?? "" },
    { id: "patientLegacyId", header: "Legacy Id", sortable: false, filter: false, value: (row) => contacts.get(row.contact_id)?.label ?? "" },
    { id: "branchOfficeName", header: "Branch", sortable: false, filter: false, value: (row) => branchName(branches, row.branch_id) },
  ];

  return (
    <Card>
      <DataGrid
        label={bucket?.label ?? "Resupply Bucket"}
        columns={columns}
        rows={rows}
        total={page.data?.total}
        query={query}
        onQueryChange={onQueryChange}
        loading={page.isPending}
        error={page.error ? messageOf(page.error) : undefined}
        rowKey={(row) => row.id}
        storageKey={`resupply-bucket-${bucket?.id ?? "all"}`}
        exportName={`resupply-${bucket?.id ?? "all"}`}
        emptyText="No Records Found."
      />
    </Card>
  );
}

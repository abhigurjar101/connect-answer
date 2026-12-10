import { useMutation, useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link, useParams } from "react-router";

import { useWorkspace } from "../../../app/WorkspaceContext";
import { fetchPayers } from "../../../features/coverage/api";
import { saveFile, sizeText } from "../../../features/documents/api";
import { downloadBundle, fetchBundles, type Bundle } from "../../../features/documents/manage";
import { fetchOrders, STATUS_LABEL, STATUSES, type OrderSearch } from "../../../features/orders/api";
import { messageOf } from "../../../lib/api";
import { Card, DataGrid, SelectField, TextField, useClassicAccess, useClassicHeader, useClassicToast, useGridQuery, type GridColumn } from "../../components";
import { SCHEDULE_RANGES, scheduleBounds, type ScheduleRange } from "./BroadcastPanel";
import { dateTimeText, listOptions, NoData, useBranches, useReferenceLists } from "./common";
import { OrderDocuments, useOrderShares } from "./OrderDocuments";
import "./chatPortals.css";

/**
 * The old Facility Portal (`lab-portal`): bucket cards and the 20 most recent open orders,
 * a filtered list per bucket, and the list of zipped downloads (the zips the person asked
 * for from these lists).
 *
 * The old buckets were configured per client. Orders here have four statuses, so each
 * status is a bucket; the list behind it is filtered by that status.
 */

const BUCKET_TONE: Record<string, "blue" | "orange" | "teal" | "red"> = { open: "blue", on_hold: "orange", done: "teal", cancelled: "red" };

export const bucketPath = (status: string) => `/classic/labPortal/labPortalBucketList/${status}`;

function Bucket({ status }: { status: string }) {
  const { tenant } = useWorkspace();
  const count = useQuery({
    queryKey: ["classic", "facility-bucket", tenant.id, status],
    staleTime: 60_000,
    retry: false,
    queryFn: () => fetchOrders(tenant.id, { status, limit: 1 }).then((found) => found.total),
  });
  const label = `${STATUS_LABEL[status] ?? status} Orders`;
  return (
    <Link className="cc-bucket" data-tone={BUCKET_TONE[status] ?? "blue"} to={bucketPath(status)}>
      <span className="cc-bucket-label">{label}</span>
      <span className="cc-bucket-count" aria-label={`${label}: ${count.data ?? "loading"}`}>
        {count.data === undefined ? "…" : count.data.toLocaleString()}
      </span>
    </Link>
  );
}

export function FacilityPortalPage() {
  const { tenant } = useWorkspace();
  const canSee = useClassicAccess().can("documents.see");
  useClassicHeader(
    useMemo(
      () => ({
        title: "Facility Portal Dashboard",
        actions: canSee ? (
          <Link className="cc-btn" to="/classic/labPortal/facilityPortaldownloadList">
            Download Files
          </Link>
        ) : undefined,
      }),
      [canSee],
    ),
  );
  const recent = useQuery({
    queryKey: ["classic", "facility-recent", tenant.id],
    retry: false,
    queryFn: () => fetchOrders(tenant.id, { status: "open", limit: 20 }),
  });
  return (
    <div>
      <div className="cc-buckets">
        {STATUSES.map((status) => (
          <Bucket key={status} status={status} />
        ))}
      </div>
      <Card title="20 Most Recent Open Orders">
        <OrderDocuments
          label="20 Most Recent Open Orders"
          storageKey="classic.facilityPortal.recent"
          orders={recent.data?.rows ?? []}
          loading={recent.isPending}
          error={recent.error ? messageOf(recent.error) : undefined}
        />
      </Card>
    </div>
  );
}

interface BucketFilters {
  orderType: string;
  status: string;
  branch: string;
  documentKind: string;
  doctor: string;
  /** A place the orders were shared with in the pro portal. */
  facility: string;
  payer: string;
  setup: ScheduleRange;
}

const SAVED_BUCKET_FILTERS = "classic.facilityPortal.filters";
const NO_BUCKET_FILTERS: BucketFilters = { orderType: "", status: "", branch: "", documentKind: "", doctor: "", facility: "", payer: "", setup: "" };
/** With a facility chosen, the orders are matched in the browser, from this many. */
export const FACILITY_SCAN = 200;

function savedFilters(): Partial<BucketFilters> {
  try {
    const raw = window.localStorage.getItem(SAVED_BUCKET_FILTERS);
    return raw ? (JSON.parse(raw) as Partial<BucketFilters>) : {};
  } catch {
    return {};
  }
}

export function FacilityBucketPage() {
  const { code = "open" } = useParams();
  return <BucketList key={code} code={code} />;
}

function BucketList({ code }: { code: string }) {
  const { tenant } = useWorkspace();
  const lists = useReferenceLists();
  const branches = useBranches();
  const title = `${STATUS_LABEL[code] ?? code} Orders`;
  useClassicHeader(
    useMemo(
      () => ({
        title,
        crumbs: [{ label: "Facility Portal", to: "/classic/labPortal/labPortalBucketList" }],
      }),
      [title],
    ),
  );
  const toast = useClassicToast();
  const shares = useOrderShares();
  const facilities = [...new Map(shares.map((share) => [share.place_id, share.place_name])).entries()].map(([value, label]) => ({ value, label }));
  const payers = useQuery({
    queryKey: ["classic", "facility-payers", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: () => fetchPayers(tenant.id, { limit: 200 }).catch(() => ({ rows: [], total: 0 })),
  });
  const start: BucketFilters = { ...NO_BUCKET_FILTERS, ...savedFilters(), status: STATUSES.includes(code) ? code : "" };
  const [filters, setFilters] = useState<BucketFilters>(start);
  const [searched, setSearched] = useState<BucketFilters | null>(null);
  const { query, onQueryChange } = useGridQuery();

  const orders = useQuery({
    queryKey: ["classic", "facility-orders", tenant.id, searched, query.offset, query.limit],
    enabled: searched !== null,
    retry: false,
    queryFn: async () => {
      const facility = searched?.facility ?? "";
      const search: OrderSearch = facility ? { limit: FACILITY_SCAN } : { offset: query.offset, limit: query.limit };
      if (searched?.status) search.status = searched.status;
      if (searched?.orderType) search.order_type = searched.orderType;
      if (searched?.branch) search.branch_id = searched.branch;
      if (searched?.doctor.trim()) search.prescriber = searched.doctor.trim();
      if (searched?.payer) search.payer_id = searched.payer;
      Object.assign(search, scheduleBounds(searched?.setup ?? ""));
      const found = await fetchOrders(tenant.id, search);
      if (!facility) return found;
      const shared = new Set(shares.filter((share) => share.place_id === facility).map((share) => share.order_id));
      const rows = found.rows.filter((order) => shared.has(order.id));
      return { rows: rows.slice(query.offset, query.offset + query.limit), total: rows.length };
    },
  });

  return (
    <div>
      <form
        className="cp-filter-card"
        aria-label="Search orders"
        onSubmit={(event) => {
          event.preventDefault();
          onQueryChange({ ...query, offset: 0 });
          setSearched({ ...filters });
        }}
      >
        <SelectField
          label="Order Type"
          placeholder="Select"
          options={listOptions(lists, "order_type", "orders")}
          value={filters.orderType}
          onChange={(event) => setFilters({ ...filters, orderType: event.target.value })}
        />
        <SelectField
          label="Workflow Status"
          placeholder="Select"
          options={STATUSES.map((status) => ({ value: status, label: STATUS_LABEL[status] ?? status }))}
          value={filters.status}
          onChange={(event) => setFilters({ ...filters, status: event.target.value })}
        />
        <SelectField
          label="Document Type"
          placeholder="Select"
          options={listOptions(lists, "document_type", "documents")}
          value={filters.documentKind}
          onChange={(event) => setFilters({ ...filters, documentKind: event.target.value })}
        />
        <SelectField
          label="Branch Office"
          placeholder="Select"
          options={branches.map((branch) => ({ value: branch.id, label: branch.name }))}
          value={filters.branch}
          onChange={(event) => setFilters({ ...filters, branch: event.target.value })}
        />
        <TextField label="Doctor" placeholder="Name or NPI" maxLength={100} value={filters.doctor} onChange={(event) => setFilters({ ...filters, doctor: event.target.value })} />
        <SelectField label="Facility" placeholder="Select" options={facilities} value={filters.facility} onChange={(event) => setFilters({ ...filters, facility: event.target.value })} />
        <SelectField
          label="Insurance"
          placeholder="Select"
          options={(payers.data?.rows ?? []).map((payer) => ({ value: payer.payer_id, label: payer.name }))}
          value={filters.payer}
          onChange={(event) => setFilters({ ...filters, payer: event.target.value })}
        />
        <SelectField
          label="Setup Date"
          placeholder="Select"
          options={SCHEDULE_RANGES}
          value={filters.setup}
          onChange={(event) => setFilters({ ...filters, setup: event.target.value as ScheduleRange })}
        />
        <div className="cp-filter-actions">
          <button
            type="button"
            className="cc-btn cc-btn-stroked"
            onClick={() => {
              try {
                const { status: _status, ...kept } = filters;
                window.localStorage.setItem(SAVED_BUCKET_FILTERS, JSON.stringify(kept));
                toast.success("Filter saved successfully.");
              } catch {
                toast.error("The filter could not be saved in this browser.");
              }
            }}
          >
            Save Filter
          </button>
          <button type="submit" className="cc-btn cc-btn-accent">
            Search
          </button>
          <button
            type="button"
            className="cc-btn cc-btn-stroked"
            onClick={() => {
              setFilters(NO_BUCKET_FILTERS);
              setSearched(null);
              try {
                window.localStorage.removeItem(SAVED_BUCKET_FILTERS);
              } catch {
                // nothing stored
              }
            }}
          >
            Clear
          </button>
        </div>
      </form>
      {searched === null ? (
        <Card>
          <NoData text="Please select the filter criteria and click on search to view the data." />
        </Card>
      ) : (
        <Card>
          <OrderDocuments
            label={title}
            storageKey="classic.facilityPortal.bucket"
            orders={orders.data?.rows ?? []}
            total={orders.data?.total ?? 0}
            query={query}
            onQueryChange={onQueryChange}
            loading={orders.isFetching}
            error={orders.error ? messageOf(orders.error) : undefined}
            documentKind={searched.documentKind}
            downloadAll
          />
        </Card>
      )}
    </div>
  );
}

const lapsed = (bundle: Bundle, now = Date.now()) => new Date(bundle.expires_at).getTime() <= now;

/** The old "Download Files" list: the zips the person asked for from the Facility Portal
 *  lists, newest first. A zip lapses after a while and must then be made again. */
export function FacilityDownloadsPage() {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  useClassicHeader(useMemo(() => ({ title: "Download Files", crumbs: [{ label: "Facility Portal", to: "/classic/labPortal/labPortalBucketList" }] }), []));
  const zips = useQuery({
    queryKey: ["classic", "facility-zips", tenant.id],
    retry: false,
    queryFn: () => fetchBundles(tenant.id),
  });
  const download = useMutation({
    mutationFn: (id: string) => downloadBundle(tenant.id, id),
    onSuccess: (file) => saveFile(file),
    onError: (error) => toast.error(messageOf(error)),
  });
  const columns: GridColumn<Bundle>[] = [
    { id: "name", header: "Download Name", value: (row) => row.name || "documents" },
    { id: "status", header: "Download Status", value: (row) => (lapsed(row) ? "Expired" : "Ready") },
    { id: "documents", header: "Total Documents", value: (row) => String(row.file_count) },
    { id: "zips", header: "Total Zip Files", value: () => "1" },
    { id: "size", header: "Total Zip Size", value: (row) => sizeText(row.size_bytes) },
    { id: "created", header: "Created On", value: (row) => dateTimeText(row.created_at) },
    { id: "expires", header: "Available Until", value: (row) => dateTimeText(row.expires_at) },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      cell: (row) => (
        <button type="button" className="cc-btn cc-btn-stroked" style={{ height: 24 }} disabled={lapsed(row) || download.isPending} onClick={() => download.mutate(row.id)}>
          Download
        </button>
      ),
    },
  ];
  return (
    <Card title="Download Files">
      <DataGrid
        label="Download Files"
        columns={columns}
        rows={zips.data ?? []}
        rowKey={(row) => row.id}
        loading={zips.isPending}
        error={zips.error ? messageOf(zips.error) : undefined}
        emptyText="No zipped downloads yet. Pick documents in a Facility Portal list and choose Download."
      />
    </Card>
  );
}

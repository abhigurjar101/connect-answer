import { useEffect, useState } from "react";
import { Link } from "react-router";

import { messageOf } from "../../lib/api";
import {
  formatWhen,
  listTenants,
  statusLabels,
  statusTones,
  type TenantList,
  type TenantSummary,
} from "./api";
import { EnterpriseDataGrid, type Column, type PageState, type SortState } from "@connect/data-grid";
import { useStaff } from "../../app/staffAuth";

const cards = ["", "pending_approval", "onboarding", "active", "suspended"];
const statuses = [
  "pending_approval",
  "onboarding",
  "active",
  "suspended",
  "archived",
  "pending_verification",
];

const columns: Column<TenantSummary>[] = [
  {
    key: "name",
    header: "Organization",
    sortKey: "name",
    render: (tenant) => (
      <strong>
        <Link to={`/admin/tenants/${tenant.id}`}>{tenant.name}</Link>
      </strong>
    ),
  },
  { key: "code", header: "Code", sortKey: "code", render: (tenant) => tenant.code },
  { key: "type", header: "Type", render: (tenant) => tenant.organization_type_label },
  {
    key: "status",
    header: "Status",
    sortKey: "lifecycle_status",
    render: (tenant) => (
      <span className="ad-chip" data-tone={statusTones[tenant.lifecycle_status]}>
        {statusLabels[tenant.lifecycle_status] ?? tenant.lifecycle_status}
      </span>
    ),
  },
  {
    key: "created",
    header: "Registered",
    sortKey: "created_at",
    render: (tenant) => formatWhen(tenant.created_at),
  },
  {
    key: "open",
    header: "",
    align: "end",
    render: (tenant) => (
      <Link className="ad-back" to={`/admin/tenants/${tenant.id}`}>
        Open<span className="visually-hidden"> {tenant.name}</span>
      </Link>
    ),
  },
];

export function TenantsListPage() {
  const { call } = useStaff();
  const [status, setStatus] = useState("");
  const [query, setQuery] = useState("");
  const [applied, setApplied] = useState("");
  const [paging, setPaging] = useState<PageState>({ page: 0, pageSize: 25 });
  const [sort, setSort] = useState<SortState>({ key: "created_at", direction: "desc" });
  const [data, setData] = useState<TenantList | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let current = true;
    setError("");
    listTenants(call, {
      status,
      query: applied,
      limit: paging.pageSize,
      offset: paging.page * paging.pageSize,
      sort: sort.key,
      direction: sort.direction,
    })
      .then((found) => {
        if (current) setData(found);
      })
      .catch((caught: unknown) => {
        if (current) setError(messageOf(caught));
      });
    return () => {
      current = false;
    };
  }, [call, status, applied, paging, sort]);

  const firstPage = () => setPaging((existing) => ({ ...existing, page: 0 }));
  const choose = (value: string) => {
    setStatus(value);
    firstPage();
  };
  const all = data ? Object.values(data.counts).reduce((sum, count) => sum + count, 0) : 0;

  return (
    <>
      <div className="ad-head">
        <div>
          <h1>Organizations</h1>
          <p className="ad-sub">Every organization on Connect Answer. Open one to review it.</p>
        </div>
        <Link className="ad-button" to="/admin/invitations">
          Invite an organization
        </Link>
      </div>

      <div className="ad-kpis" role="group" aria-label="Filter by status">
        {cards.map((value) => (
          <button
            key={value || "all"}
            type="button"
            className="ad-kpi"
            aria-pressed={status === value}
            onClick={() => choose(value)}
          >
            <span>{value ? statusLabels[value] : "All organizations"}</span>
            <strong>{data ? (value ? (data.counts[value] ?? 0) : all) : "–"}</strong>
          </button>
        ))}
      </div>

      <div className="ad-card">
        <div className="ad-toolbar">
          <form
            role="search"
            onSubmit={(event) => {
              event.preventDefault();
              setApplied(query);
              firstPage();
            }}
          >
            <label className="visually-hidden" htmlFor="tenant-search">
              Search by name or code
            </label>
            <input
              id="tenant-search"
              type="search"
              placeholder="Search by name or code"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
            <button type="submit" className="ad-button ad-button-quiet">
              Search
            </button>
          </form>
          <label className="visually-hidden" htmlFor="tenant-status">
            Status
          </label>
          <select
            id="tenant-status"
            value={status}
            onChange={(event) => choose(event.target.value)}
          >
            <option value="">All statuses</option>
            {statuses.map((value) => (
              <option key={value} value={value}>
                {statusLabels[value]}
              </option>
            ))}
          </select>
        </div>
        <EnterpriseDataGrid
          caption="Organizations"
          columns={columns}
          rows={data ? data.items : null}
          rowKey={(tenant) => tenant.id}
          total={data?.total ?? 0}
          paging={paging}
          onPaging={setPaging}
          sort={sort}
          onSort={(next) => {
            setSort(next);
            firstPage();
          }}
          error={error}
          empty="No organizations match."
        />
      </div>
    </>
  );
}

import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { useNavigate } from "react-router";

import { useWorkspace } from "../../../app/WorkspaceContext";
import { fetchManyVendorDetails } from "../../../features/inventory/purchasing";
import { fetchVendors } from "../../../features/payables/api";
import { messageOf } from "../../../lib/api";
import { DataGrid, useClassicAccess, useClassicHeader, useGridQuery } from "../../components";
import { vendorColumns } from "./columns";
import { PATHS } from "./lib";
import "./inventory.css";

/** The old Vendor list: every vendor, filtered by name or status on the server. */
export function VendorListPage() {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const navigate = useNavigate();
  const { query, onQueryChange } = useGridQuery();
  const status = query.filters.status === "Active" ? "active" : query.filters.status === "Inactive" ? "inactive" : "";
  const page = useQuery({
    queryKey: ["classic-inventory", tenant.id, "vendors", query],
    retry: false,
    queryFn: () =>
      fetchVendors(tenant.id, {
        q: query.filters.name || query.filters.email || query.filters.phone || undefined,
        status,
        offset: query.offset,
        limit: query.limit,
      }),
  });
  const canAdd = access.canWrite("payables.change");
  const header = useMemo(
    () => ({
      actions: canAdd ? (
        <button type="button" className="cc-btn cc-btn-accent" onClick={() => void navigate(PATHS.vendorAdd)}>
          Add Vendor
        </button>
      ) : undefined,
    }),
    [canAdd, navigate],
  );
  useClassicHeader(header);
  const vendorIds = (page.data?.rows ?? []).map((row) => row.id);
  const details = useQuery({
    queryKey: ["classic-inventory", tenant.id, "vendor-details-many", vendorIds],
    enabled: vendorIds.length > 0,
    retry: false,
    queryFn: () => fetchManyVendorDetails(tenant.id, vendorIds),
  });
  const columns = vendorColumns((id) => details.data?.get(id)?.fax ?? "").map((column) => ({
    ...column,
    sortable: false,
    filter: column.id === "fax" ? (false as const) : column.filter,
  }));
  return (
    <section className="cc-card">
      <div className="cc-card-body">
        <DataGrid
          label="Vendors"
          columns={columns}
          rows={page.data?.rows ?? []}
          total={page.data?.total}
          query={query}
          onQueryChange={onQueryChange}
          loading={page.isPending}
          error={page.error ? messageOf(page.error) : undefined}
          rowKey={(row) => row.id}
          onRowClick={(row) => void navigate(PATHS.vendor(row.id))}
          storageKey="inventory-vendors"
          exportName="vendors"
          emptyText="No Records Found"
        />
      </div>
    </section>
  );
}

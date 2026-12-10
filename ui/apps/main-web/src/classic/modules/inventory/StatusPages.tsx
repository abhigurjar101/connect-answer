import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router";

import { useWorkspace } from "../../../app/WorkspaceContext";
import { fetchFigures, fetchSerials } from "../../../features/inventory/api";
import { messageOf } from "../../../lib/api";
import { DataGrid, FormGrid, SelectField, useGridQuery } from "../../components";
import { figureColumns, serialColumns } from "./columns";
import { PATHS, productOptions, SERIAL_STATUS_TEXT, useLookups, warehouseOptions } from "./lib";
import { Section } from "./parts";
import "./inventory.css";

/** The old Inventory Status list: each product's quantities on order, on hand,
 *  committed, available and on rent. The new API gives these per product, across
 *  warehouses; each warehouse's stock is on the product's Inventory Status tab. */
export function InventoryStatusPage() {
  const { tenant } = useWorkspace();
  const lookups = useLookups();
  const navigate = useNavigate();
  const { query, onQueryChange } = useGridQuery();
  const search = query.filters.product || query.filters.hcpcs || "";
  const status = query.filters.status ?? "";
  const page = useQuery({
    queryKey: ["classic-inventory", tenant.id, "figures", query],
    retry: false,
    queryFn: async () => {
      const found = await fetchFigures(tenant.id, {
        search: search || undefined,
        include_inactive: status !== "Active",
        offset: query.offset,
        limit: query.limit,
      });
      return status === "Inactive"
        ? {
            rows: found.rows.filter((row) => !row.item.active),
            total: found.total,
          }
        : found;
    },
  });
  const columns = figureColumns(lookups, true).map((column) => ({
    ...column,
    sortable: false,
    filter: ["product", "hcpcs", "status"].includes(column.id) ? column.filter : (false as const),
  }));
  return (
    <section className="cc-card">
      <div className="cc-card-body">
        <DataGrid
          label="Inventory Status"
          columns={columns}
          rows={page.data?.rows ?? []}
          total={page.data?.total}
          query={query}
          onQueryChange={onQueryChange}
          loading={page.isPending}
          error={page.error ? messageOf(page.error) : undefined}
          rowKey={(row) => row.item.id}
          onRowClick={(row) => void navigate(PATHS.product(row.item.id, "inventoryStatus"))}
          storageKey="inventory-status"
          exportName="inventory-status"
          emptyText="No Records Found"
        />
      </div>
    </section>
  );
}

const STATUS_OPTIONS = Object.entries(SERIAL_STATUS_TEXT).map(([value, label]) => ({ value, label }));

/** The old Search Serial No Status page: each serial unit, where it is, its order and
 *  its status, searched by product, warehouse and status. */
export function SerialNoStatusPage() {
  const { tenant } = useWorkspace();
  const lookups = useLookups();
  const { query, onQueryChange } = useGridQuery();
  const itemId = query.filters.item_id ?? "";
  const locationId = query.filters.location_id ?? "";
  const status = query.filters.status_code ?? "";
  const page = useQuery({
    queryKey: ["classic-inventory", tenant.id, "serials", query],
    retry: false,
    queryFn: () =>
      fetchSerials(tenant.id, {
        item_id: itemId || undefined,
        location_id: locationId || undefined,
        status: status || undefined,
        offset: query.offset,
        limit: query.limit,
      }),
  });
  const setFilter = (key: string, value: string) =>
    onQueryChange({
      ...query,
      offset: 0,
      filters: { ...query.filters, [key]: value },
    });
  const columns = serialColumns(lookups, true).map((column) => ({
    ...column,
    sortable: false,
    filter: false as const,
  }));
  return (
    <div className="inv-page">
      <Section title="Search Serial No Status">
        <FormGrid>
          <SelectField
            label="Product"
            placeholder="All"
            options={productOptions(lookups, (row) => row.serialized)}
            value={itemId}
            onChange={(event) => setFilter("item_id", event.target.value)}
          />
          <SelectField
            label="Warehouse"
            placeholder="All"
            options={warehouseOptions(lookups)}
            value={locationId}
            onChange={(event) => setFilter("location_id", event.target.value)}
          />
          <SelectField label="Workflow" placeholder="All" options={STATUS_OPTIONS} value={status} onChange={(event) => setFilter("status_code", event.target.value)} />
        </FormGrid>
      </Section>
      <section className="cc-card">
        <div className="cc-card-body">
          <DataGrid
            label="Serial numbers"
            columns={columns}
            rows={page.data?.rows ?? []}
            total={page.data?.total}
            query={query}
            onQueryChange={onQueryChange}
            loading={page.isPending}
            error={page.error ? messageOf(page.error) : undefined}
            rowKey={(row) => row.id}
            storageKey="inventory-serials"
            exportName="serial-numbers"
            emptyText="No Records Found"
          />
        </div>
      </section>
    </div>
  );
}

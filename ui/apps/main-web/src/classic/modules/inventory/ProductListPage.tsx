import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useNavigate } from "react-router";

import { useWorkspace } from "../../../app/WorkspaceContext";
import { fetchItems, saveItem, type Item } from "../../../features/inventory/api";
import { messageOf } from "../../../lib/api";
import { DataGrid, useClassicAccess, useClassicHeader, useGridQuery, type GridColumn } from "../../components";
import { BulkActionDialog } from "./BulkActionDialog";
import { productColumns } from "./columns";
import { PATHS, useListOptions, useLookups } from "./lib";
import { useRunner } from "./parts";
import "./inventory.css";

/** The old Product Management list: every product, a check box on each row for Bulk
 *  Action (change status), and Add Product. */
export function ProductListPage() {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const lookups = useLookups();
  const categories = useListOptions("product_category");
  const groups = useListOptions("product_group");
  const navigate = useNavigate();
  const client = useQueryClient();
  const { run } = useRunner();
  const { query, onQueryChange } = useGridQuery();
  const [chosen, setChosen] = useState<Map<string, Item>>(new Map());
  const [bulk, setBulk] = useState(false);
  const status = query.filters.status ?? "";
  const search = query.filters.code || query.filters.name || query.filters.billing_code || "";
  const page = useQuery({
    queryKey: ["classic-inventory", tenant.id, "products", query],
    retry: false,
    queryFn: async () => {
      const found = await fetchItems(tenant.id, {
        search: search || undefined,
        include_inactive: status !== "Active",
        offset: query.offset,
        limit: query.limit,
      });
      return status === "Inactive" ? { rows: found.rows.filter((row) => !row.active), total: found.total } : found;
    },
  });
  const canChange = access.canWrite("inventory.settings.change");
  const header = useMemo(
    () => ({
      title: "Product Management",
      actions: canChange ? (
        <button type="button" className="cc-btn cc-btn-accent" onClick={() => void navigate(PATHS.productAdd)}>
          Add Product
        </button>
      ) : undefined,
    }),
    [canChange, navigate],
  );
  useClassicHeader(header);
  const toggle = (row: Item) =>
    setChosen((current) => {
      const next = new Map(current);
      if (next.has(row.id)) next.delete(row.id);
      else next.set(row.id, row);
      return next;
    });
  const columns: GridColumn<Item>[] = [
    ...(canChange
      ? [
          {
            id: "pick",
            header: "",
            sortable: false,
            filter: false as const,
            width: 40,
            cell: (row: Item) => (
              <input type="checkbox" aria-label={`Choose ${row.code}`} checked={chosen.has(row.id)} onClick={(event) => event.stopPropagation()} onChange={() => toggle(row)} />
            ),
          },
        ]
      : []),
    ...productColumns(lookups, { categories, groups }).map((column) => ({
      ...column,
      sortable: false,
      filter: ["vendor", "category", "group"].includes(column.id) ? (false as const) : column.filter,
    })),
  ];
  const applyBulk = (active: boolean) =>
    void run(async () => {
      for (const item of chosen.values()) {
        await saveItem(tenant.id, item.id, {
          name: item.name,
          billing_code: item.billing_code,
          manufacturer: item.manufacturer,
          unit: item.unit,
          reorder_point: item.reorder_point,
          active,
          keep_cost: true,
        });
      }
      setChosen(new Map());
      setBulk(false);
      await client.invalidateQueries({
        queryKey: ["classic-inventory", tenant.id],
      });
    }, "Status updated successfully.");
  return (
    <div className="inv-page">
      <section className="cc-card">
        <div className="cc-card-body">
          <DataGrid
            label="Products"
            columns={columns}
            rows={page.data?.rows ?? []}
            total={page.data?.total}
            query={query}
            onQueryChange={onQueryChange}
            loading={page.isPending}
            error={page.error ? messageOf(page.error) : undefined}
            rowKey={(row) => row.id}
            onRowClick={(row) => void navigate(PATHS.product(row.id))}
            storageKey="inventory-products"
            exportName="products"
            emptyText="No Records Found"
          />
        </div>
      </section>
      {chosen.size ? (
        <div className="inv-footer">
          <button type="button" className="cc-btn inv-green" onClick={() => setBulk(true)}>
            Bulk Action
          </button>
        </div>
      ) : null}
      {bulk ? <BulkActionDialog count={chosen.size} onApply={applyBulk} onClose={() => setBulk(false)} /> : null}
    </div>
  );
}

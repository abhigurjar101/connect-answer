import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { useNavigate, useSearchParams } from "react-router";

import { useWorkspace } from "../../../app/WorkspaceContext";
import { fetchManyPoDetails } from "../../../features/inventory/purchasing";
import { fetchPos } from "../../../features/payables/api";
import { messageOf } from "../../../lib/api";
import { DataGrid, Tabs, useClassicAccess, useClassicHeader, useGridQuery } from "../../components";
import { poColumns } from "./columns";
import { PATHS, PO_TABS, useLookups } from "./lib";
import "./inventory.css";

type PoTab = keyof typeof PO_TABS;

function PoGrid({ tab }: { tab: PoTab }) {
  const { tenant } = useWorkspace();
  const lookups = useLookups();
  const navigate = useNavigate();
  const { query, onQueryChange } = useGridQuery();
  const page = useQuery({
    queryKey: ["classic-inventory", tenant.id, "pos", tab, query],
    retry: false,
    queryFn: () =>
      fetchPos(
        tenant.id,
        {
          q: query.filters.number || undefined,
          offset: query.offset,
          limit: query.limit,
        },
        PO_TABS[tab],
      ),
  });
  const poIds = (page.data?.rows ?? []).map((row) => row.id);
  const details = useQuery({
    queryKey: ["classic-inventory", tenant.id, "po-details", poIds],
    enabled: poIds.length > 0,
    retry: false,
    queryFn: () => fetchManyPoDetails(tenant.id, poIds),
  });
  const columns = poColumns(lookups, (po) => lookups.location(details.data?.get(po.id)?.location_id)).map((column) => ({
    ...column,
    sortable: false,
    filter: column.id === "number" ? column.filter : (false as const),
  }));
  return (
    <DataGrid
      label={`Purchase orders, ${tab}`}
      columns={columns}
      rows={page.data?.rows ?? []}
      total={page.data?.total}
      query={query}
      onQueryChange={onQueryChange}
      loading={page.isPending}
      error={page.error ? messageOf(page.error) : undefined}
      rowKey={(row) => row.id}
      onRowClick={(row) => void navigate(PATHS.purchaseOrder(row.id))}
      storageKey={`inventory-po-${tab}`}
      exportName={`purchase-orders-${tab}`}
      emptyText="No Records Found"
    />
  );
}

/** The old Purchase Order page: Open, Completed and Cancelled tabs, and Add. */
export function PurchaseOrderListPage() {
  const access = useClassicAccess();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const tab = (["open", "completed", "cancelled"] as const).find((key) => key === params.get("tab")) ?? "open";
  const canAdd = access.canWrite("payables.change");
  const header = useMemo(
    () => ({
      actions: canAdd ? (
        <button type="button" className="cc-btn cc-btn-accent" onClick={() => void navigate(PATHS.purchaseOrderAdd)}>
          Add Purchase Order
        </button>
      ) : undefined,
    }),
    [canAdd, navigate],
  );
  useClassicHeader(header);
  return (
    <section className="cc-card">
      <div className="cc-card-body">
        <Tabs
          label="Purchase Order"
          value={tab}
          onChange={(next) => setParams({ tab: next }, { replace: true })}
          items={[
            { id: "open", label: "Open", content: <PoGrid tab="open" /> },
            {
              id: "completed",
              label: "Completed",
              content: <PoGrid tab="completed" />,
            },
            {
              id: "cancelled",
              label: "Cancelled",
              content: <PoGrid tab="cancelled" />,
            },
          ]}
        />
      </div>
    </section>
  );
}

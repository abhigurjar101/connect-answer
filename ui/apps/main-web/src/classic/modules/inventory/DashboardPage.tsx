import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";

import { useWorkspace } from "../../../app/WorkspaceContext";
import { fetchFigures, fetchItems, fetchSerials, fetchTopItems, fetchTransfers, type Figures } from "../../../features/inventory/api";
import { fetchPos, fetchPurchases, fetchVendors } from "../../../features/payables/api";
import { Card, DataGrid, DateField, LoadState, SelectField, Tabs, useClassicAccess, type GridColumn } from "../../components";
import { poColumns, productColumns, purchaseColumns, serialColumns, transferColumns } from "./columns";
import { PATHS, PO_TABS, today, useLookups } from "./lib";
import { Bucket } from "./parts";

/**
 * The old Inventory Dashboard: a row of buckets (each a count that opens its list), the
 * Top Products bar chart, the Inventory Status pie, and "Recent Five" tabs.
 */

type Tone = "teal" | "orange" | "blue" | "red";

interface BucketDef {
  id: string;
  label: string;
  to: string;
  tone: Tone;
  permission: string;
  count: (tenantId: string) => Promise<number>;
}

const BUCKETS: BucketDef[] = [
  {
    id: "vendors",
    label: "Vendor",
    to: PATHS.vendors,
    tone: "blue",
    permission: "payables.see",
    count: (t) => fetchVendors(t, { limit: 1 }).then((p) => p.total),
  },
  {
    id: "products",
    label: "Product",
    to: PATHS.products,
    tone: "teal",
    permission: "inventory.see",
    count: (t) => fetchItems(t, { limit: 1 }).then((p) => p.total),
  },
  {
    id: "purchaseOrder",
    label: "Purchase Order",
    to: PATHS.purchaseOrders,
    tone: "orange",
    permission: "payables.see",
    count: (t) => fetchPos(t, { limit: 1 }, PO_TABS.open).then((p) => p.total),
  },
  {
    id: "purchases",
    label: "Purchase",
    to: PATHS.purchases,
    tone: "blue",
    permission: "payables.see",
    count: (t) => fetchPurchases(t, { limit: 1 }).then((p) => p.total),
  },
  {
    id: "transferInventory",
    label: "Transfer Inventory",
    to: PATHS.transfers,
    tone: "orange",
    permission: "inventory.see",
    count: async (t) => {
      const [requested, shipped] = await Promise.all([fetchTransfers(t, { status: "requested", limit: 1 }), fetchTransfers(t, { status: "shipped", limit: 1 })]);
      return requested.total + shipped.total;
    },
  },
  {
    id: "inventoryStatus",
    label: "Inventory Status",
    to: PATHS.inventoryStatus,
    tone: "teal",
    permission: "inventory.see",
    count: (t) => fetchFigures(t, { limit: 1 }).then((p) => p.total),
  },
  {
    id: "serialNoStatus",
    label: "Serial No. Status",
    to: PATHS.serialNoStatus,
    tone: "red",
    permission: "inventory.see",
    count: (t) => fetchSerials(t, { limit: 1 }).then((p) => p.total),
  },
];

function BucketRow() {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const navigate = useNavigate();
  const shown = BUCKETS.filter((bucket) => access.can(bucket.permission));
  const counts = useQuery({
    queryKey: ["classic-inventory", tenant.id, "buckets"],
    staleTime: 60_000,
    retry: false,
    queryFn: async () => {
      const found: Record<string, number | null> = {};
      await Promise.all(
        BUCKETS.map(async (bucket) => {
          try {
            found[bucket.id] = await bucket.count(tenant.id);
          } catch {
            found[bucket.id] = null;
          }
        }),
      );
      return found;
    },
  });
  return (
    <div className="cc-buckets">
      {shown
        .filter((bucket) => counts.data?.[bucket.id] !== null)
        .map((bucket) => (
          <Bucket key={bucket.id} label={bucket.label} to={bucket.to} tone={bucket.tone} count={counts.data?.[bucket.id]} onOpen={(to) => void navigate(to)} />
        ))}
    </div>
  );
}

const PRODUCT_TYPES = [
  { value: "on_rent", label: "On Rent" },
  { value: "on_order", label: "On Order" },
  { value: "committed", label: "On Commited" },
];

interface Bar {
  label: string;
  name: string;
  value: number;
}

/** The ten products most delivered (on rent) or committed between the two days, by their stock
 *  movements, or most ordered on purchase orders made between them. */
function TopProducts() {
  const { tenant } = useWorkspace();
  const lookups = useLookups();
  const [type, setType] = useState("on_rent");
  const [start, setStart] = useState(() => new Date(Date.now() - 7 * 86_400_000).toISOString().slice(0, 10));
  const [end, setEnd] = useState(today);
  const wrong = !start || !end ? "Start Date and End Date are Required" : end < start ? "End Date must be on or after Start Date" : "";
  const bars = useQuery({
    queryKey: ["classic-inventory", tenant.id, "top-products", type, start, end],
    enabled: !wrong,
    retry: false,
    queryFn: async (): Promise<Bar[]> => {
      if (type !== "on_order") {
        const found = await fetchTopItems(tenant.id, type === "on_rent" ? "delivered" : "committed", start, end);
        return found.map((row) => ({ label: row.code, name: row.name, value: row.units }));
      }
      const pos = await fetchPos(tenant.id, { created_from: start, created_to: end, limit: 200 });
      const totals = new Map<string, number>();
      for (const po of pos.rows) {
        if (po.status === "cancelled") continue;
        for (const line of po.lines) if (line.item_id) totals.set(line.item_id, (totals.get(line.item_id) ?? 0) + line.quantity);
      }
      return [...totals.entries()].map(([id, value]) => ({ label: lookups.item(id)?.code ?? "", name: lookups.item(id)?.name ?? "", value }));
    },
  });
  const top = (bars.data ?? [])
    .filter((row) => row.value > 0)
    .sort((a, b) => b.value - a.value)
    .slice(0, 10);
  const max = Math.max(10, ...top.map((row) => row.value));
  return (
    <Card
      title="Top Products"
      actions={
        <div className="inv-chart-filters">
          <SelectField label="Product Type" options={PRODUCT_TYPES} value={type} onChange={(event) => setType(event.target.value)} />
          <DateField label="Start Date" required value={start} max={end || undefined} onChange={(event) => setStart(event.target.value)} />
          <DateField label="End Date" required value={end} min={start || undefined} onChange={(event) => setEnd(event.target.value)} error={wrong || undefined} />
        </div>
      }
    >
      {bars.isError ? (
        <p className="inv-note cc-field-error">{(bars.error as Error).message}</p>
      ) : bars.isPending && !wrong ? (
        <p className="inv-note">Loading…</p>
      ) : top.length === 0 ? (
        <p className="inv-note">No Records Found</p>
      ) : (
        <div className="inv-bars" role="img" aria-label={`Top products by ${PRODUCT_TYPES.find((row) => row.value === type)?.label}`}>
          {top.map((row) => (
            <div className="inv-bar" key={row.label} title={`${row.label} - ${row.name}: Quantity ${row.value}`}>
              <span>{row.value}</span>
              <span className="inv-bar-fill" style={{ height: `${(row.value / max) * 100}%` }} />
              <span className="inv-bar-label">{row.label}</span>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}

const PIE = [
  { label: "Orders", color: "#ff748b", value: (row: Figures) => row.on_order },
  {
    label: "On - Hand",
    color: "#6d8fea",
    value: (row: Figures) => row.on_hand,
  },
  {
    label: "Committed",
    color: "#00b4cc",
    value: (row: Figures) => row.held_for_orders + row.held_for_transfers,
  },
  {
    label: "Available",
    color: "#5f7d8b",
    value: (row: Figures) => row.available,
  },
  {
    label: "On - Rent",
    color: "#ffe7a3",
    value: (row: Figures) => row.on_rent,
  },
];

function StatusPie({ figures }: { figures: Figures[] }) {
  const parts = PIE.map((part) => ({
    ...part,
    total: figures.reduce((sum, row) => sum + Math.max(0, part.value(row)), 0),
  }));
  const sum = parts.reduce((total, part) => total + part.total, 0);
  let angle = 0;
  const slices = parts.map((part) => {
    const share = sum ? part.total / sum : 0;
    const start = angle;
    angle += share * Math.PI * 2;
    return { ...part, start, end: angle, share };
  });
  const point = (a: number) => [50 + 45 * Math.sin(a), 50 - 45 * Math.cos(a)];
  return (
    <Card title="Inventory Status">
      <div className="inv-pie">
        <svg width="180" height="180" viewBox="0 0 100 100" role="img" aria-label="Inventory status">
          {sum === 0 ? <circle cx="50" cy="50" r="45" fill="#e0e0e0" /> : null}
          {slices
            .filter((slice) => slice.share > 0)
            .map((slice) =>
              slice.share >= 0.9999 ? (
                <circle key={slice.label} cx="50" cy="50" r="45" fill={slice.color} />
              ) : (
                <path
                  key={slice.label}
                  fill={slice.color}
                  d={`M50 50 L${point(slice.start).join(" ")} A45 45 0 ${slice.end - slice.start > Math.PI ? 1 : 0} 1 ${point(slice.end).join(" ")} Z`}
                >
                  <title>{`${slice.label}: ${slice.total}`}</title>
                </path>
              ),
            )}
        </svg>
        <ul className="inv-legend">
          {parts.map((part) => (
            <li key={part.label}>
              <i style={{ background: part.color }} />
              {part.label}: {part.total.toLocaleString()}
            </li>
          ))}
        </ul>
      </div>
    </Card>
  );
}

function RecentFive() {
  const { tenant } = useWorkspace();
  const lookups = useLookups();
  const access = useClassicAccess();
  const navigate = useNavigate();
  const recent = useQuery({
    queryKey: ["classic-inventory", tenant.id, "recent-five"],
    retry: false,
    queryFn: async () => {
      const safe = async <T,>(load: () => Promise<{ rows: T[] }>): Promise<T[]> => {
        try {
          return (await load()).rows;
        } catch {
          return [];
        }
      };
      const [items, pos, purchases, transfers, serials] = await Promise.all([
        safe(() => fetchItems(tenant.id, { limit: 5 })),
        safe(() => fetchPos(tenant.id, { limit: 5 })),
        safe(() => fetchPurchases(tenant.id, { limit: 5 })),
        safe(() => fetchTransfers(tenant.id, { limit: 5 })),
        safe(() => fetchSerials(tenant.id, { limit: 5 })),
      ]);
      return { items, pos, purchases, transfers, serials };
    },
  });
  const data = recent.data;
  const grid = <T,>(label: string, rows: T[], columns: GridColumn<T>[], key: (row: T) => string, open?: (row: T) => void) =>
    rows.length === 0 ? (
      <p className="inv-note cc-field-error">No Records Found</p>
    ) : (
      <DataGrid label={label} columns={columns} rows={rows} rowKey={key} onRowClick={open} pageSizes={[5]} defaultPageSize={5} />
    );
  return (
    <section className="cc-card inv-recent" aria-label="Recent Five">
      <span className="inv-recent-tag">Recent Five</span>
      <div className="cc-card-body">
        <LoadState loading={recent.isPending} error={recent.error}>
          {data ? (
            <Tabs
              label="Recent Five"
              items={[
                {
                  id: "products",
                  label: "Products",
                  content: grid(
                    "Recent products",
                    data.items,
                    productColumns(lookups),
                    (row) => row.id,
                    access.can("inventory.see") ? (row) => void navigate(PATHS.product(row.id)) : undefined,
                  ),
                },
                {
                  id: "po",
                  label: "Purchase Order",
                  content: grid(
                    "Recent purchase orders",
                    data.pos,
                    poColumns(lookups),
                    (row) => row.id,
                    (row) => void navigate(PATHS.purchaseOrder(row.id)),
                  ),
                },
                {
                  id: "purchases",
                  label: "Purchases",
                  content: grid(
                    "Recent purchases",
                    data.purchases,
                    purchaseColumns(lookups, false),
                    (row) => row.id,
                    (row) => void navigate(PATHS.purchase(row.id)),
                  ),
                },
                {
                  id: "transfers",
                  label: "Transfer Inventory",
                  content: grid(
                    "Recent transfers",
                    data.transfers,
                    transferColumns(lookups),
                    (row) => row.id,
                    (row) => void navigate(PATHS.transfer(row.id)),
                  ),
                },
                {
                  id: "serials",
                  label: "Serial Number",
                  content: grid("Recent serial numbers", data.serials, serialColumns(lookups, true), (row) => row.id),
                },
              ]}
            />
          ) : null}
        </LoadState>
      </div>
    </section>
  );
}

export function DashboardPage() {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const figures = useQuery({
    queryKey: ["classic-inventory", tenant.id, "dashboard-figures"],
    retry: false,
    enabled: access.can("inventory.see"),
    queryFn: () => fetchFigures(tenant.id, { limit: 200 }).then((page) => page.rows),
  });
  return (
    <div className="inv-page">
      <BucketRow />
      {access.can("inventory.see") ? (
        <>
          <div className="inv-row">
            <div className="inv-wide">
              <TopProducts />
            </div>
            <StatusPie figures={figures.data ?? []} />
          </div>
          <RecentFive />
        </>
      ) : null}
    </div>
  );
}

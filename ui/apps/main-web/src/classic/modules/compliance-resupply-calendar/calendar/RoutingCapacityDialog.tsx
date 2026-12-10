import { useQuery } from "@tanstack/react-query";
import { Clock, Network, Package, User, Warehouse } from "lucide-react";
import { useState } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchCapacity, type Load } from "../../../../features/scheduling/routesApi";
import { messageOf } from "../../../../lib/api";
import { Dialog } from "../../../components/Dialog";
import { DateField } from "../../../components/Fields";
import { MultiSelect, NoData, todayIso, useBranchList, useWarehouses, warehouseBranches } from "./shared";

/**
 * "Routing Capacity" (the old routing-capacity modal): Technician, Warehouse and Branch
 * tabs over the same filter (Routing Date, Warehouse, Branch Office). The new API gives
 * each resource's working time, booked time, free time and appointments for a day. A
 * technician's capacity is their working time times the appointments they take at once;
 * a warehouse's is that of the technicians of its branch (inventory's warehouses).
 */

type CapacityTab = "technician" | "warehouse" | "branch";
const TABS: { key: CapacityTab; label: string; icon: typeof User }[] = [
  { key: "technician", label: "Technician", icon: User },
  { key: "warehouse", label: "Warehouse", icon: Warehouse },
  { key: "branch", label: "Branch", icon: Network },
];

const hhmm = (minutes: number) => `${String(Math.floor(minutes / 60)).padStart(2, "0")}:${String(minutes % 60).padStart(2, "0")}`;
const initials = (name: string) =>
  name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0]!.toUpperCase())
    .join("");

function Track({ percent }: { percent: number }) {
  return (
    <div className="cc-cap-track" role="progressbar" aria-valuenow={Math.round(percent)} aria-valuemin={0} aria-valuemax={100}>
      <div className="cc-cap-fill" style={{ width: `${Math.min(100, Math.max(0, percent))}%` }} />
    </div>
  );
}

export function RoutingCapacityDialog({
  day: firstDay,
  branchIds: firstBranches,
  warehouseIds: firstWarehouses = [],
  onClose,
}: {
  day: string;
  branchIds: string[];
  warehouseIds?: string[];
  onClose: () => void;
}) {
  const { tenant } = useWorkspace();
  const branches = useBranchList();
  const warehouses = useWarehouses();
  const [tab, setTab] = useState<CapacityTab>("technician");
  const [day, setDay] = useState(firstDay || todayIso());
  const [branchIds, setBranchIds] = useState(firstBranches);
  const [warehouseIds, setWarehouseIds] = useState(firstWarehouses);
  const [searched, setSearched] = useState<{ day: string; branchIds: string[]; warehouseIds: string[] }>({ day: firstDay || todayIso(), branchIds: firstBranches, warehouseIds: firstWarehouses });
  const narrowed = warehouseBranches(warehouses, searched.warehouseIds);

  const branchId = searched.branchIds.length === 1 ? searched.branchIds[0] : undefined;
  const loads = useQuery({
    queryKey: ["classic", "calendar", "capacity", tenant.id, searched.day, branchId],
    retry: false,
    queryFn: () => fetchCapacity(tenant.id, searched.day, branchId),
  });
  const rows = (loads.data ?? []).filter(
    (item) =>
      (item.kind === "person" || item.kind === "vehicle") &&
      (searched.branchIds.length === 0 || !item.branch_id || searched.branchIds.includes(item.branch_id)) &&
      (!narrowed || !item.branch_id || narrowed.has(item.branch_id)),
  );
  const room = (item: Load) => item.working_minutes * Math.max(1, item.capacity);
  const working = rows.reduce((sum, item) => sum + room(item), 0);
  const held = rows.reduce((sum, item) => sum + item.held_minutes, 0);
  const routed = rows.reduce((sum, item) => sum + item.appointments, 0);
  const totalPercent = working ? (held / working) * 100 : 0;

  const byBranch = new Map<string, Load[]>();
  for (const item of rows) {
    const key = item.branch_id ?? "";
    byBranch.set(key, [...(byBranch.get(key) ?? []), item]);
  }
  const branchName = (id: string) => (id ? (branches.find((item) => item.id === id)?.name ?? "Branch") : "No branch");
  const warehousesOf = (id: string) => warehouses.filter((item) => item.branch_id === id).length;
  const shownWarehouses = warehouses.filter(
    (item) =>
      (searched.warehouseIds.length === 0 || searched.warehouseIds.includes(item.id)) &&
      (searched.branchIds.length === 0 || !item.branch_id || searched.branchIds.includes(item.branch_id)),
  );

  return (
    <Dialog
      title="Routing Capacity"
      onClose={onClose}
      width={1000}
      actions={
        <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
          Close
        </button>
      }
    >
      <div className="cc-cap-tabs" role="group" aria-label="Capacity by">
        {TABS.map((item) => {
          const Icon = item.icon;
          return (
            <button key={item.key} type="button" aria-pressed={tab === item.key} onClick={() => setTab(item.key)}>
              <Icon size={16} aria-hidden /> {item.label}
            </button>
          );
        })}
      </div>
      <div className="cc-cal-filter" style={{ padding: 0 }}>
        <DateField label="Routing Date" value={day} onChange={(event) => setDay(event.target.value || todayIso())} />
        <MultiSelect label="Warehouse" required allLabel="All" options={warehouses.map((item) => ({ value: item.id, label: item.name }))} value={warehouseIds} onChange={setWarehouseIds} />
        <MultiSelect label="Branch Office" allLabel="All" options={branches.map((item) => ({ value: item.id, label: item.name }))} value={branchIds} onChange={setBranchIds} />
        <div className="cc-cal-filter-actions">
          <button type="button" className="cc-btn" onClick={() => setSearched({ day, branchIds, warehouseIds })}>
            Search
          </button>
          <button
            type="button"
            className="cc-btn cc-btn-stroked"
            onClick={() => {
              setDay(todayIso());
              setBranchIds([]);
              setWarehouseIds([]);
            }}
          >
            Clear
          </button>
        </div>
      </div>
      {loads.isPending ? (
        <p className="cc-loading" role="status">
          Loading...
        </p>
      ) : loads.error ? (
        <div className="cc-alert" data-tone="error" role="alert">
          {messageOf(loads.error)}
        </div>
      ) : tab === "warehouse" ? (
        shownWarehouses.length === 0 ? (
          <NoData text="No warehouse is set up. Warehouses are inventory's stock locations of the kind warehouse." />
        ) : (
          <table className="cc-cap-table" aria-label="Warehouse Routing Details">
            <thead>
              <tr>
                <th>Warehouse</th>
                <th>Branch Office</th>
                <th className="cc-num">Technicians</th>
                <th className="cc-num">Capacity (hours)</th>
                <th className="cc-num">Orders Routed</th>
                <th className="cc-num">Remaining (hours)</th>
                <th>Utilization</th>
              </tr>
            </thead>
            <tbody>
              {shownWarehouses.map((item) => {
                const list = item.branch_id ? rows.filter((row) => row.branch_id === item.branch_id) : rows;
                const w = list.reduce((sum, row) => sum + room(row), 0);
                const h = list.reduce((sum, row) => sum + row.held_minutes, 0);
                const percent = w ? (h / w) * 100 : 0;
                return (
                  <tr key={item.id}>
                    <td>
                      <Warehouse size={14} aria-hidden /> {item.name}
                    </td>
                    <td>{item.branch_id ? branchName(item.branch_id) : "All"}</td>
                    <td className="cc-num">{list.length}</td>
                    <td className="cc-num">{hhmm(w)}</td>
                    <td className="cc-num">{list.reduce((sum, row) => sum + row.appointments, 0)}</td>
                    <td className="cc-num">{hhmm(Math.max(0, w - h))}</td>
                    <td style={{ minWidth: 140 }}>
                      <strong>{percent.toFixed(2)}%</strong>
                      <Track percent={percent} />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )
      ) : rows.length === 0 ? (
        <NoData />
      ) : tab === "technician" ? (
        <>
          <div className="cc-cap-card">
            <Package size={28} aria-hidden style={{ color: "var(--cc-blue)" }} />
            <div className="cc-cap-main">
              <div style={{ fontWeight: 700, marginBottom: 6 }}>Total Routing Capacity</div>
              <Track percent={totalPercent} />
            </div>
            <div className="cc-cap-stat">
              <strong>{hhmm(working)}</strong>
              <span>Total Capacity (hours)</span>
            </div>
            <div className="cc-cap-stat">
              <strong>{routed}</strong>
              <span>Routed</span>
            </div>
            <div className="cc-cap-stat">
              <strong>{hhmm(Math.max(0, working - held))}</strong>
              <span>Remaining (hours)</span>
            </div>
          </div>
          <table className="cc-cap-table" aria-label="Routed Orders">
            <thead>
              <tr>
                <th>Name</th>
                <th>Working Hours</th>
                <th className="cc-num">Capacity</th>
                <th className="cc-num">Routed</th>
                <th className="cc-num">Remaining</th>
                <th>Utilization</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((item) => (
                <tr key={item.resource_id}>
                  <td>
                    <span className="cc-badge" aria-hidden style={{ marginRight: 8 }}>
                      {initials(item.name)}
                    </span>
                    {item.name}
                    {!item.working_minutes ? " (Not Available)" : ""}
                  </td>
                  <td>
                    <Clock size={14} aria-hidden /> Total <strong>{hhmm(item.working_minutes)}</strong> · Remaining <strong>{hhmm(item.free_minutes)}</strong>
                  </td>
                  <td className="cc-num" title={`${item.capacity} at once`}>
                    {hhmm(room(item))}
                  </td>
                  <td className="cc-num">{item.appointments}</td>
                  <td className="cc-num">{hhmm(item.free_minutes)}</td>
                  <td style={{ minWidth: 140 }}>
                    <strong>{item.used_percent.toFixed(2)}%</strong>
                    <Track percent={item.used_percent} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      ) : (
        <table className="cc-cap-table" aria-label="Branch Routing Details">
          <thead>
            <tr>
              <th>Branch Office</th>
              <th className="cc-num">Warehouses</th>
              <th className="cc-num">Technicians</th>
              <th className="cc-num">Capacity (hours)</th>
              <th className="cc-num">Orders Routed</th>
              <th className="cc-num">Remaining (hours)</th>
              <th>Utilization</th>
            </tr>
          </thead>
          <tbody>
            {[...byBranch.entries()].map(([id, list]) => {
              const w = list.reduce((sum, item) => sum + room(item), 0);
              const h = list.reduce((sum, item) => sum + item.held_minutes, 0);
              const percent = w ? (h / w) * 100 : 0;
              return (
                <tr key={id || "none"}>
                  <td>{branchName(id)}</td>
                  <td className="cc-num">{id ? warehousesOf(id) : 0}</td>
                  <td className="cc-num">{list.length}</td>
                  <td className="cc-num">{hhmm(w)}</td>
                  <td className="cc-num">{list.reduce((sum, item) => sum + item.appointments, 0)}</td>
                  <td className="cc-num">{hhmm(Math.max(0, w - h))}</td>
                  <td style={{ minWidth: 140 }}>
                    <strong>{percent.toFixed(2)}%</strong>
                    <Track percent={percent} />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </Dialog>
  );
}

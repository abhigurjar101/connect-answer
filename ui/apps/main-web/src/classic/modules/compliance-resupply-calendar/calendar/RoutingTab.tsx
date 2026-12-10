import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ChevronRight, ChevronsLeft, Clock, Building2, List, Map as MapIcon, Network, Package, PieChart, Route as RouteIcon, Save, Search, UserCog } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { Link } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import type { Appointment, Resource } from "../../../../features/scheduling/api";
import { addStops, addTransfers, fetchQueue, fetchRoutes, planRoute, servedFrom, type Place, type Transfer } from "../../../../features/scheduling/routesApi";
import { deliveryRoutes, type DeliveryRoute, type DeliveryStop } from "./deliveryRoutes";
import type { Order } from "../../../../features/orders/api";
import { messageOf } from "../../../../lib/api";
import { DataGrid, type GridColumn } from "../../../components/DataGrid";
import { Dialog } from "../../../components/Dialog";
import { DateField } from "../../../components/Fields";
import { useClassicToast } from "../../../components/Toasts";
import { useClassicAccess } from "../../../shell/access";
import { CancelAppointmentDialog, RescheduleDialog } from "./AppointmentDialogs";
import { RoutingCapacityDialog } from "./RoutingCapacityDialog";
import {
  CalendarTabs,
  MultiSelect,
  NoData,
  orderPath,
  patientPath,
  readFilter,
  saveFilter,
  TAB,
  timeText,
  todayIso,
  useBranchList,
  useCalendarHeader,
  useOrdersById,
  usePatientNames,
  useResources,
  useWarehouses,
  warehouseBranches,
  words,
} from "./shared";
import type { Location } from "../../../../features/inventory/api";

/**
 * Calendar > Route Planning: the day's routing queue (deliveries on no route) and the
 * routed orders by technician, as a tree (two panes) or a list (grid). Choose deliveries
 * and inventory transfers, then technicians, and Route; Reschedule and Cancel act on the
 * queue. "View Capacity" shows each technician's day, and the route icon shows a
 * technician's stops.
 *
 * Warehouses are inventory's stock locations of the kind warehouse. A delivery belongs to a
 * warehouse that serves its ZIP code (inventory's service areas) or, when none does, to the
 * warehouses of its branch; a transfer to the warehouse it leaves from or goes to; a
 * technician to the warehouses of their branch.
 */

interface RoutingFilter {
  day: string;
  branchIds: string[];
  warehouseIds?: string[];
}

/** A transfer's id in the picked list, apart from appointment ids. */
const TRANSFER = "transfer:";

/** Whether a queued delivery goes out from one of the chosen warehouses. */
export function fromWarehouses(appointment: Appointment, places: Place[] | undefined, chosen: string[], warehouses: Location[]): boolean {
  if (!chosen.length) return true;
  if (places?.length) return places.some((place) => chosen.includes(place.location_id));
  const branches = warehouseBranches(warehouses, chosen);
  return !branches || !appointment.branch_id || branches.has(appointment.branch_id);
}

const transferIn = (transfer: Transfer, chosen: string[]) => !chosen.length || chosen.includes(transfer.source.location_id) || chosen.includes(transfer.destination.location_id);

const FILTER_KEY = "calendar-routing";

export function RoutingTab() {
  const toast = useClassicToast();
  const access = useClassicAccess();
  const branches = useBranchList();
  const warehouses = useWarehouses();
  const [draft, setDraft] = useState<RoutingFilter>(() => {
    const saved = readFilter<RoutingFilter>(FILTER_KEY);
    return { branchIds: saved?.branchIds ?? [], warehouseIds: saved?.warehouseIds ?? [], day: todayIso() };
  });
  const [applied, setApplied] = useState<RoutingFilter | null>(null);
  const [tree, setTree] = useState(true);
  const [capacity, setCapacity] = useState(false);
  useCalendarHeader(TAB.routing);

  return (
    <div>
      <CalendarTabs />
      <form
        className="cc-card cc-cal-filter"
        aria-label="Route planning filter"
        onSubmit={(event) => {
          event.preventDefault();
          setApplied({ ...draft });
        }}
      >
        <DateField label="Routing Date" value={draft.day} onChange={(event) => setDraft({ ...draft, day: event.target.value || todayIso() })} />
        <MultiSelect
          label="Warehouse"
          required
          allLabel="All"
          options={warehouses.map((item) => ({ value: item.id, label: item.name }))}
          value={draft.warehouseIds ?? []}
          onChange={(warehouseIds) => setDraft({ ...draft, warehouseIds })}
        />
        <MultiSelect
          label="Branch Office"
          allLabel="All"
          options={branches.map((item) => ({ value: item.id, label: item.name }))}
          value={draft.branchIds}
          onChange={(branchIds) => setDraft({ ...draft, branchIds })}
        />
        <div className="cc-cal-filter-actions">
          {access.canManage ? (
            <button type="button" className="cc-btn cc-btn-accent" aria-label="View Capacity" title="View Capacity" onClick={() => setCapacity(true)}>
              <PieChart size={16} aria-hidden />
            </button>
          ) : null}
          <button
            type="button"
            className="cc-btn cc-btn-accent"
            aria-label={tree ? "Switch to List View" : "Switch to Tree View"}
            title={tree ? "Switch to List View" : "Switch to Tree View"}
            onClick={() => setTree(!tree)}
          >
            {tree ? <List size={16} aria-hidden /> : <Network size={16} aria-hidden />}
          </button>
          <button
            type="button"
            className="cc-btn cc-btn-stroked"
            aria-label="Save Filter"
            title="Save Filter"
            onClick={() => (saveFilter(FILTER_KEY, draft) ? toast.success("Filter saved successfully.") : toast.error("The filter could not be saved in this browser."))}
          >
            <Save size={16} aria-hidden />
          </button>
          <button
            type="button"
            className="cc-btn cc-btn-stroked"
            onClick={() => {
              setDraft({ day: todayIso(), branchIds: [], warehouseIds: [] });
              setApplied(null);
              setTree(true);
            }}
          >
            Clear
          </button>
          <button type="submit" className="cc-btn">
            Search
          </button>
        </div>
      </form>
      {applied ? <RoutingBoard key={`${applied.day}-${applied.branchIds.join(",")}-${(applied.warehouseIds ?? []).join(",")}-${tree}`} filter={applied} tree={tree} /> : <NoData />}
      {capacity ? <RoutingCapacityDialog day={draft.day} branchIds={draft.branchIds} warehouseIds={draft.warehouseIds ?? []} onClose={() => setCapacity(false)} /> : null}
    </div>
  );
}

const inBranches = (branchIds: string[], id: string | null) => branchIds.length === 0 || !id || branchIds.includes(id);

function RoutingBoard({ filter, tree }: { filter: RoutingFilter; tree: boolean }) {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const toast = useClassicToast();
  const client = useQueryClient();
  const canRoute = access.canWrite("scheduling.routes.change");
  const canBook = access.canWrite("scheduling.change");
  const resources = useResources();
  const branches = useBranchList();
  const warehouses = useWarehouses();
  const chosenWarehouses = filter.warehouseIds ?? [];
  const techBranches = warehouseBranches(warehouses, chosenWarehouses);
  const inWarehouses = (id: string | null) => !techBranches || !id || techBranches.has(id);
  const branchId = filter.branchIds.length === 1 ? filter.branchIds[0] : undefined;

  const queue = useQuery({
    queryKey: ["classic", "calendar", "route-queue", tenant.id, filter.day, branchId],
    retry: false,
    queryFn: () => fetchQueue(tenant.id, filter.day, branchId),
  });
  const routes = useQuery({
    queryKey: ["classic", "calendar", "routes", tenant.id, filter.day, branchId],
    retry: false,
    queryFn: () => fetchRoutes(tenant.id, filter.day, branchId).then(deliveryRoutes),
  });

  const served = queue.data ? servedFrom(queue.data) : new Map<string, Place[]>();
  const waiting = (queue.data?.appointments ?? []).filter((item) => inBranches(filter.branchIds, item.branch_id) && fromWarehouses(item, served.get(item.id), chosenWarehouses, warehouses));
  const transfers = (queue.data?.transfers ?? []).filter(
    (item) => transferIn(item, chosenWarehouses) && (inBranches(filter.branchIds, item.source.branch_id) || inBranches(filter.branchIds, item.destination.branch_id)),
  );
  const dayRoutes = (routes.data ?? []).filter((item) => item.status !== "cancelled" && inBranches(filter.branchIds, item.branch_id) && inWarehouses(item.branch_id));
  const technicians = resources.filter((item) => item.active && (item.kind === "person" || item.kind === "vehicle") && inBranches(filter.branchIds, item.branch_id) && inWarehouses(item.branch_id));
  const warehouseOf = (appointmentId: string) => served.get(appointmentId)?.[0]?.name ?? "";
  const stops = dayRoutes.flatMap((route) => route.stops);
  const patients = usePatientNames([...waiting.map((item) => item.contact_id), ...stops.map((stop) => stop.appointment.contact_id)]);
  const orders = useOrdersById([...waiting.map((item) => item.order_id), ...stops.map((stop) => stop.appointment.order_id)]);
  const branchName = (id: string | null) => branches.find((item) => item.id === id)?.name ?? "";
  const resourceName = (id: string | null) => (id ? (resources.find((item) => item.id === id)?.name ?? "") : "");

  const [pickedQueue, setPickedQueue] = useState<string[]>([]);
  const [pickedTechs, setPickedTechs] = useState<string[]>([]);
  const [submitted, setSubmitted] = useState(false);
  const [busy, setBusy] = useState(false);
  const [assign, setAssign] = useState(false);
  const [dialog, setDialog] = useState<"reschedule" | "cancel" | null>(null);
  const [mapFor, setMapFor] = useState<string | null>(null);
  const [mapOpen, setMapOpen] = useState(false);

  const refresh = () => client.invalidateQueries({ queryKey: ["classic", "calendar"] });

  /** Puts the deliveries and transfers on the technicians' routes, shared out in turn. */
  const routeTo = async (pickedIds: string[], techIds: string[]) => {
    const shares = techIds.map(() => [] as string[]);
    pickedIds.forEach((id, index) => shares[index % techIds.length]!.push(id));
    for (const [index, techId] of techIds.entries()) {
      const ids = shares[index]!;
      if (!ids.length) continue;
      const open = dayRoutes.find((item) => item.resource_id === techId && (item.status === "planned" || item.status === "started"));
      const routeId = open ? open.id : (await planRoute(tenant.id, filter.day, techId)).id;
      const appointmentIds = ids.filter((id) => !id.startsWith(TRANSFER));
      const transferIds = ids.filter((id) => id.startsWith(TRANSFER)).map((id) => id.slice(TRANSFER.length));
      if (appointmentIds.length) await addStops(tenant.id, routeId, appointmentIds);
      if (transferIds.length) await addTransfers(tenant.id, routeId, transferIds);
    }
  };

  const submitTree = async () => {
    setSubmitted(true);
    if (!pickedQueue.length || !pickedTechs.length) return;
    setBusy(true);
    try {
      await routeTo(pickedQueue, pickedTechs);
      toast.success("Orders routed successfully.");
      setPickedQueue([]);
      setPickedTechs([]);
      setSubmitted(false);
      await refresh();
    } catch (error) {
      toast.error(messageOf(error));
    } finally {
      setBusy(false);
    }
  };

  const submitList = () => {
    if (!pickedQueue.length) {
      toast.error("Please select at least one order from the routing queue.");
      return;
    }
    setAssign(true);
  };

  const loading = queue.isPending || routes.isPending;
  const failed = queue.error ?? routes.error;
  const lookups = { orders, patients, resources };
  const mapRoute = mapFor ? dayRoutes.find((item) => item.resource_id === mapFor) : undefined;

  return (
    <section className="cc-card cc-cal-section" aria-label="Route planning">
      {failed ? (
        <div className="cc-alert" data-tone="error" role="alert">
          {messageOf(failed)}
        </div>
      ) : loading ? (
        <p className="cc-loading" role="status">
          Loading...
        </p>
      ) : tree ? (
        <div className="cc-route-split">
          <QueuePane
            items={waiting}
            transfers={transfers}
            warehouseOf={warehouseOf}
            picked={pickedQueue}
            onPick={setPickedQueue}
            hint={submitted && !pickedQueue.length ? "At least one order / inventory transfer must be selected" : undefined}
            patients={patients}
            orders={orders}
            branchName={branchName}
            resourceName={resourceName}
          />
          <RoutedPane
            technicians={technicians}
            routes={dayRoutes}
            picked={pickedTechs}
            onPick={setPickedTechs}
            hint={submitted && !pickedTechs.length ? "At least one Technician must be selected" : undefined}
            patients={patients}
            orders={orders}
            branchName={branchName}
            onShowRoute={(techId) => {
              setMapFor(techId);
              setMapOpen(true);
            }}
          />
        </div>
      ) : (
        <RoutingGrid waiting={waiting} transfers={transfers} warehouseOf={warehouseOf} routes={dayRoutes} picked={pickedQueue} onPick={setPickedQueue} patients={patients} orders={orders} branchName={branchName} resourceName={resourceName} />
      )}
      <div className="cc-route-foot">
        {canRoute ? (
          <button type="button" className="cc-btn cc-btn-accent" disabled={busy || loading} onClick={() => (tree ? void submitTree() : submitList())}>
            Route
          </button>
        ) : null}
        {canBook && waiting.length ? (
          <>
            <button type="button" className="cc-btn cc-btn-accent" onClick={() => setDialog("reschedule")}>
              Reschedule
            </button>
            <button type="button" className="cc-btn cc-btn-accent" onClick={() => setDialog("cancel")}>
              Cancel
            </button>
          </>
        ) : null}
      </div>
      <div className="cc-route-map">
        <button type="button" className="cc-nav-link" aria-expanded={mapOpen} onClick={() => setMapOpen(!mapOpen)}>
          {mapOpen ? <ChevronRight size={18} aria-hidden /> : <ChevronsLeft size={18} aria-hidden />}
          <MapIcon size={16} aria-hidden />
          <span>Technician Route{mapRoute ? `: ${mapRoute.resource_name}` : ""}</span>
        </button>
        {mapOpen ? (
          mapRoute ? (
            <ol aria-label={`${mapRoute.resource_name}'s stops`}>
              {mapRoute.stops.map((stop) => (
                <li key={stop.id}>
                  <b>{timeText(stop.appointment.local_starts)}</b> {stop.title || patients.get(stop.appointment.contact_id ?? "") || "Stop"}
                  {stop.order_number ? ` (${stop.order_number})` : ""} - {stop.appointment.address || "No address"}
                  {stop.drive_minutes !== null ? <span className="cc-route-muted"> {stop.drive_minutes} min drive</span> : null}
                </li>
              ))}
            </ol>
          ) : (
            <p className="cc-route-muted" style={{ padding: 8 }}>
              Click a technician&apos;s route icon to show the route for the day.
            </p>
          )
        ) : null}
      </div>
      {assign ? (
        <AssignTechnicianDialog
          technicians={technicians}
          onClose={() => setAssign(false)}
          onSave={async (techIds) => {
            await routeTo(pickedQueue, techIds);
            toast.success("Orders routed successfully.");
            setPickedQueue([]);
            await refresh();
          }}
        />
      ) : null}
      {dialog === "reschedule" ? <RescheduleDialog title="Route" appointments={waiting} lookups={lookups} onClose={() => setDialog(null)} /> : null}
      {dialog === "cancel" ? <CancelAppointmentDialog appointments={waiting} lookups={lookups} onClose={() => setDialog(null)} /> : null}
    </section>
  );
}

function PaneSearch({ all, onAll, search, onSearch, label }: { all: boolean; onAll: (on: boolean) => void; search: string; onSearch: (text: string) => void; label: string }) {
  return (
    <div className="cc-route-search">
      <label className="cc-check">
        <input type="checkbox" checked={all} onChange={(event) => onAll(event.target.checked)} />
        <span>Select All</span>
      </label>
      <Search size={16} aria-hidden style={{ color: "var(--cc-icon)" }} />
      <input type="search" placeholder="Search" aria-label={`Search ${label}`} value={search} onChange={(event) => onSearch(event.target.value)} />
    </div>
  );
}

interface RowLookups {
  patients: Map<string, string>;
  orders: Map<string, Order>;
  branchName: (id: string | null) => string;
}

function matches(appointment: Appointment, text: string, look: RowLookups, extra = ""): boolean {
  if (!text.trim()) return true;
  const order = appointment.order_id ? look.orders.get(appointment.order_id) : undefined;
  const hay = [look.patients.get(appointment.contact_id ?? "") ?? "", order?.number ?? "", order?.order_type ?? "", appointment.address, extra].join(" ").toLowerCase();
  return hay.includes(text.trim().toLowerCase());
}

/** One delivery: patient, preferred technician and time, order# | type | status, branch. */
function DeliveryRow({
  appointment,
  title,
  orderNumber,
  look,
  preferred,
  check,
  timeTitle,
  warehouse,
}: {
  appointment: Appointment;
  title?: string;
  orderNumber?: string;
  look: RowLookups;
  preferred?: string;
  check?: ReactNode;
  timeTitle: string;
  warehouse?: string;
}) {
  const order = appointment.order_id ? look.orders.get(appointment.order_id) : undefined;
  const patient = title || (appointment.contact_id && look.patients.get(appointment.contact_id)) || "Patient";
  const number = orderNumber || order?.number || (appointment.order_id ? "Order" : "");
  const branch = look.branchName(appointment.branch_id);
  return (
    <div className="cc-route-row">
      {check}
      <div className="cc-route-body">
        <div className="cc-route-line cc-route-main">
          <span>{appointment.contact_id ? <Link to={patientPath(appointment.contact_id)}>{patient}</Link> : patient}</span>
          <span className="cc-route-line">
            {preferred ? (
              <span className="cc-route-muted" title="Preferred Technician">
                <UserCog size={12} aria-hidden /> {preferred}
              </span>
            ) : null}
            <span className="cc-route-muted" title={timeTitle}>
              <Clock size={12} aria-hidden /> {timeText(appointment.local_starts)} - {timeText(appointment.local_ends)}
            </span>
          </span>
        </div>
        <div className="cc-route-line" style={{ fontWeight: 700 }}>
          {appointment.order_id ? <Link to={orderPath(appointment.order_id)}>{number}</Link> : <span>--</span>}
          <span>|</span>
          <span>{order ? words(order.order_type) : "--"}</span>
          <span>|</span>
          <span>{order ? words(order.status) : "--"}</span>
        </div>
        {branch || warehouse ? (
          <div className="cc-route-line">
            {branch ? (
              <span className="cc-route-muted" title={branch}>
                <Building2 size={12} aria-hidden /> {branch}
              </span>
            ) : null}
            {warehouse ? (
              <span className="cc-route-muted" title="Warehouse">
                <Package size={12} aria-hidden /> {warehouse}
              </span>
            ) : null}
          </div>
        ) : null}
      </div>
    </div>
  );
}

/** One inventory transfer waiting to be carried: from one warehouse to another. */
function TransferRow({ transfer, check }: { transfer: Transfer; check?: ReactNode }) {
  return (
    <div className="cc-route-row">
      {check}
      <div className="cc-route-body">
        <div className="cc-route-line cc-route-main">
          <span>Inventory Transfer {transfer.number}</span>
          <span className="cc-route-muted">
            {transfer.units} units, {transfer.lines} lines
          </span>
        </div>
        <div className="cc-route-line">
          <span className="cc-route-muted" title="Warehouse">
            <Package size={12} aria-hidden /> {transfer.source.name}
          </span>
          <span>to</span>
          <span className="cc-route-muted" title="To Warehouse">
            <Package size={12} aria-hidden /> {transfer.destination.name}
          </span>
        </div>
      </div>
    </div>
  );
}

const transferMatches = (transfer: Transfer, text: string) =>
  !text.trim() || [transfer.number, transfer.source.name, transfer.destination.name].join(" ").toLowerCase().includes(text.trim().toLowerCase());

function QueuePane({
  items,
  transfers,
  warehouseOf,
  picked,
  onPick,
  hint,
  resourceName,
  ...look
}: RowLookups & {
  items: Appointment[];
  transfers: Transfer[];
  warehouseOf: (appointmentId: string) => string;
  picked: string[];
  onPick: (ids: string[]) => void;
  hint?: string;
  resourceName: (id: string | null) => string;
}) {
  const [search, setSearch] = useState("");
  const [open, setOpen] = useState(true);
  const shown = items.filter((item) => matches(item, search, look));
  const shownTransfers = transfers.filter((item) => transferMatches(item, search));
  const every = [...items.map((item) => item.id), ...transfers.map((item) => `${TRANSFER}${item.id}`)];
  return (
    <div className="cc-route-pane" aria-label="Routing Queue" role="region">
      <PaneSearch label="routing queue" all={every.length > 0 && picked.length === every.length} onAll={(on) => onPick(on ? every : [])} search={search} onSearch={setSearch} />
      {hint ? <div className="cc-route-hint">{hint}</div> : null}
      <div className="cc-route-tech">
        <button type="button" className="cc-icon-button" aria-label={open ? "Fold Routing Queue" : "Open Routing Queue"} onClick={() => setOpen(!open)}>
          {open ? <ChevronDown size={16} aria-hidden /> : <ChevronRight size={16} aria-hidden />}
        </button>
        <span>Routing Queue</span>
      </div>
      {open ? (
        shown.length || shownTransfers.length ? (
          <>
          {shown.map((item) => (
            <DeliveryRow
              key={item.id}
              appointment={item}
              look={look}
              warehouse={warehouseOf(item.id)}
              preferred={resourceName(item.resource_id)}
              timeTitle="Preferred Start - End Time"
              check={
                <input
                  type="checkbox"
                  aria-label={`Select ${look.patients.get(item.contact_id ?? "") ?? "delivery"} ${timeText(item.local_starts)}`}
                  checked={picked.includes(item.id)}
                  onChange={(event) => onPick(event.target.checked ? [...picked, item.id] : picked.filter((id) => id !== item.id))}
                />
              }
            />
          ))}
          {shownTransfers.map((item) => {
            const key = `${TRANSFER}${item.id}`;
            return (
              <TransferRow
                key={key}
                transfer={item}
                check={
                  <input
                    type="checkbox"
                    aria-label={`Select transfer ${item.number}`}
                    checked={picked.includes(key)}
                    onChange={(event) => onPick(event.target.checked ? [...picked, key] : picked.filter((id) => id !== key))}
                  />
                }
              />
            );
          })}
          </>
        ) : (
          <NoData />
        )
      ) : null}
    </div>
  );
}

function RoutedPane({
  technicians,
  routes,
  picked,
  onPick,
  hint,
  onShowRoute,
  ...look
}: RowLookups & {
  technicians: Resource[];
  routes: DeliveryRoute[];
  picked: string[];
  onPick: (ids: string[]) => void;
  hint?: string;
  onShowRoute: (techId: string) => void;
}) {
  const [search, setSearch] = useState("");
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const rows = useMemo(() => {
    const list: { id: string; name: string; branchId: string | null; stops: DeliveryStop[] }[] = technicians.map((tech) => ({
      id: tech.id,
      name: tech.name,
      branchId: tech.branch_id,
      stops: routes.filter((route) => route.resource_id === tech.id).flatMap((route) => route.stops),
    }));
    for (const route of routes) {
      if (!list.some((row) => row.id === route.resource_id)) list.push({ id: route.resource_id, name: route.resource_name, branchId: route.branch_id, stops: route.stops });
    }
    return list.sort((a, b) => b.stops.length - a.stops.length);
  }, [technicians, routes]);
  const text = search.trim().toLowerCase();
  const shown = rows.filter((row) => !text || row.name.toLowerCase().includes(text) || row.stops.some((stop) => matches(stop.appointment, search, look, `${stop.title} ${stop.order_number}`)));

  return (
    <div className="cc-route-pane" aria-label="Routed Orders" role="region">
      <PaneSearch label="routed orders" all={rows.length > 0 && picked.length === rows.length} onAll={(on) => onPick(on ? rows.map((row) => row.id) : [])} search={search} onSearch={setSearch} />
      {hint ? <div className="cc-route-hint">{hint}</div> : null}
      <div className="cc-route-group">Routed Orders</div>
      {shown.length === 0 ? <NoData /> : null}
      {shown.map((row) => {
        const expanded = open[row.id] ?? row.stops.length > 0;
        const stops = text && !row.name.toLowerCase().includes(text) ? row.stops.filter((stop) => matches(stop.appointment, search, look, `${stop.title} ${stop.order_number}`)) : row.stops;
        return (
          <div key={row.id}>
            <div className="cc-route-tech">
              <button type="button" className="cc-icon-button" aria-label={expanded ? `Fold ${row.name}` : `Open ${row.name}`} onClick={() => setOpen({ ...open, [row.id]: !expanded })}>
                {expanded ? <ChevronDown size={16} aria-hidden /> : <ChevronRight size={16} aria-hidden />}
              </button>
              <input
                type="checkbox"
                aria-label={`Select ${row.name}`}
                checked={picked.includes(row.id)}
                onChange={(event) => onPick(event.target.checked ? [...picked, row.id] : picked.filter((id) => id !== row.id))}
              />
              <UserCog size={16} aria-hidden style={{ color: "var(--cc-icon)" }} />
              <span>{row.name}</span>
              {look.branchName(row.branchId) ? (
                <span className="cc-route-branch">
                  <Building2 size={12} aria-hidden /> {look.branchName(row.branchId)}
                </span>
              ) : null}
              <span style={{ flex: 1 }} />
              {row.stops.length ? (
                <button type="button" className="cc-icon-button" title="Click to Show Technician Route for the day" aria-label={`Show ${row.name}'s route`} onClick={() => onShowRoute(row.id)}>
                  <RouteIcon size={18} aria-hidden style={{ color: "var(--cc-orange)" }} />
                </button>
              ) : null}
            </div>
            {expanded ? (
              stops.length ? (
                stops.map((stop) => <DeliveryRow key={stop.id} appointment={stop.appointment} title={stop.title} orderNumber={stop.order_number} look={look} timeTitle="Start - End Time" />)
              ) : (
                <div className="cc-route-hint" style={{ marginLeft: 32 }}>
                  No data found to display.
                </div>
              )
            ) : null}
          </div>
        );
      })}
    </div>
  );
}

interface GridRow {
  id: string;
  routed: boolean;
  status: string;
  patient: string;
  orderNumber: string;
  orderType: string;
  orderStatus: string;
  branch: string;
  technician: string;
  wareHouse: string;
  toWareHouse: string;
  appointment: Appointment | null;
}

function RoutingGrid({
  waiting,
  transfers,
  warehouseOf,
  routes,
  picked,
  onPick,
  patients,
  orders,
  branchName,
  resourceName,
}: RowLookups & {
  waiting: Appointment[];
  transfers: Transfer[];
  warehouseOf: (appointmentId: string) => string;
  routes: DeliveryRoute[];
  picked: string[];
  onPick: (ids: string[]) => void;
  resourceName: (id: string | null) => string;
}) {
  const row = (appointment: Appointment, routed: boolean, status: string, technician: string, title?: string, number?: string): GridRow => {
    const order = appointment.order_id ? orders.get(appointment.order_id) : undefined;
    return {
      id: appointment.id,
      routed,
      status,
      patient: title || patients.get(appointment.contact_id ?? "") || "Patient",
      orderNumber: number || order?.number || "",
      orderType: order ? words(order.order_type) : "",
      orderStatus: order ? words(order.status) : "",
      branch: branchName(appointment.branch_id),
      technician,
      wareHouse: routed ? "" : warehouseOf(appointment.id),
      toWareHouse: "",
      appointment,
    };
  };
  const transferRow = (transfer: Transfer): GridRow => ({
    id: `${TRANSFER}${transfer.id}`,
    routed: false,
    status: "Routing Queue",
    patient: "Inventory Transfer",
    orderNumber: transfer.number,
    orderType: "Inventory Transfer",
    orderStatus: words(transfer.status),
    branch: branchName(transfer.source.branch_id),
    technician: "",
    wareHouse: transfer.source.name,
    toWareHouse: transfer.destination.name,
    appointment: null,
  });
  const rows: GridRow[] = [
    ...waiting.map((item) => row(item, false, "Routing Queue", resourceName(item.resource_id))),
    ...transfers.map(transferRow),
    ...routes.flatMap((route) => route.stops.map((stop) => row(stop.appointment, true, stop.status_label || words(stop.status), route.resource_name, stop.title, stop.order_number))),
  ];
  const columns: GridColumn<GridRow>[] = [
    {
      id: "pick",
      header: "",
      sortable: false,
      filter: false,
      width: 52,
      value: () => "",
      cell: (item) =>
        item.routed ? null : (
          <input
            type="checkbox"
            aria-label={`Select ${item.patient} ${item.orderNumber}`}
            checked={picked.includes(item.id)}
            onClick={(event) => event.stopPropagation()}
            onChange={(event) => onPick(event.target.checked ? [...picked, item.id] : picked.filter((id) => id !== item.id))}
          />
        ),
    },
    { id: "status", header: "Status" },
    {
      id: "patient",
      header: "Patient",
      cell: (item) => (item.appointment?.contact_id ? <Link to={patientPath(item.appointment.contact_id)}>{item.patient}</Link> : item.patient),
    },
    {
      id: "orderNumber",
      header: "Order #",
      cell: (item) => (item.appointment?.order_id ? <Link to={orderPath(item.appointment.order_id)}>{item.orderNumber || "Order"}</Link> : item.orderNumber),
    },
    { id: "orderType", header: "Order Type" },
    { id: "orderStatus", header: "Order Status" },
    { id: "branch", header: "Branch Office" },
    { id: "technician", header: "Technician" },
    { id: "wareHouse", header: "Warehouse" },
    { id: "toWareHouse", header: "To Warehouse", hidden: true },
  ];
  return <DataGrid label="Route planning" columns={columns} rows={rows} rowKey={(item) => `${item.routed ? "r" : "q"}-${item.id}`} storageKey="classic-calendar-routing" exportName="route-planning" />;
}

/** "Assign Technician": the technicians to route the chosen deliveries to, or All. */
export function AssignTechnicianDialog({
  technicians,
  onClose,
  onSave,
}: {
  technicians: Resource[];
  onClose: () => void;
  onSave: (techIds: string[]) => Promise<void>;
}) {
  const toast = useClassicToast();
  const [chosen, setChosen] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const save = async () => {
    const techIds = chosen.length ? chosen : technicians.map((item) => item.id);
    if (!techIds.length) {
      toast.error("There is no technician to route to.");
      return;
    }
    setBusy(true);
    try {
      await onSave(techIds);
      onClose();
    } catch (error) {
      toast.error(messageOf(error));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      title="Assign Technician"
      onClose={onClose}
      width={480}
      actions={
        <>
          <button type="button" className="cc-btn" style={{ background: "var(--cc-success)" }} disabled={busy} onClick={() => void save()}>
            Create Route
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Close
          </button>
        </>
      }
    >
      <MultiSelect label="Technician" required allLabel="All" options={technicians.map((item) => ({ value: item.id, label: item.name }))} value={chosen} onChange={setChosen} />
      <p className="cc-route-muted">With more than one technician, the deliveries are shared out in turn.</p>
    </Dialog>
  );
}

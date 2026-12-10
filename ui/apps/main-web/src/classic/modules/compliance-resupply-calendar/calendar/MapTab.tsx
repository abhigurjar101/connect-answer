import { useQuery } from "@tanstack/react-query";
import { Save } from "lucide-react";
import { useState } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchMapPicture, fetchPositions, fetchRoutes } from "../../../../features/scheduling/routesApi";
import { deliveryRoutes, type DeliveryRoute } from "./deliveryRoutes";
import { messageOf } from "../../../../lib/api";
import { DataGrid, type GridColumn } from "../../../components/DataGrid";
import { DateField } from "../../../components/Fields";
import { useClassicToast } from "../../../components/Toasts";
import {
  CalendarTabs,
  colourOf,
  dateText,
  localOf,
  MultiSelect,
  NoData,
  readFilter,
  saveFilter,
  TAB,
  timeText,
  todayIso,
  useBranchList,
  useCalendarHeader,
  useResources,
  useTechnicians,
  useWarehouses,
  warehouseBranches,
} from "./shared";

/**
 * Calendar > Map: where the technicians are and their routes for a day. The old screen drew
 * them on Google Maps; here the positions are drawn on a picture of the map from the map
 * provider (only the box around them is sent to it; on a plain canvas while the provider
 * is not set up) and each technician's route is listed stop by stop. A technician's truck
 * is the vehicle resource they drive; the warehouses narrow to their branches.
 */

interface MapFilter {
  day: string;
  technicianIds: string[];
  branchIds: string[];
  warehouseIds?: string[];
}

const FILTER_KEY = "calendar-map";

interface TechRow {
  id: string;
  name: string;
  latitude: number | null;
  longitude: number | null;
  reportedAt: string | null;
  route: DeliveryRoute | null;
  truck: string;
}

export function MapTab() {
  const toast = useClassicToast();
  const branches = useBranchList();
  const technicians = useTechnicians();
  const warehouses = useWarehouses();
  const [draft, setDraft] = useState<MapFilter>(() => ({ technicianIds: [], branchIds: [], warehouseIds: [], ...(readFilter<Omit<MapFilter, "day">>(FILTER_KEY) ?? {}), day: todayIso() }));
  const [applied, setApplied] = useState<MapFilter | null>(null);
  useCalendarHeader(TAB.map);

  const narrowed = warehouseBranches(warehouses, draft.warehouseIds ?? []);
  const choosable = technicians.filter(
    (item) => (draft.branchIds.length === 0 || !item.branch_id || draft.branchIds.includes(item.branch_id)) && (!narrowed || !item.branch_id || narrowed.has(item.branch_id)),
  );

  return (
    <div>
      <CalendarTabs />
      <form
        className="cc-card cc-cal-filter"
        aria-label="Map filter"
        onSubmit={(event) => {
          event.preventDefault();
          setApplied({ ...draft });
        }}
      >
        <DateField label="Map Date" value={draft.day} onChange={(event) => setDraft({ ...draft, day: event.target.value || todayIso() })} />
        <MultiSelect
          label="Technician"
          required
          allLabel="All"
          options={choosable.map((item) => ({ value: item.id, label: item.name }))}
          value={draft.technicianIds}
          onChange={(technicianIds) => setDraft({ ...draft, technicianIds })}
        />
        <MultiSelect
          label="Branch Office"
          allLabel="All"
          options={branches.map((item) => ({ value: item.id, label: item.name }))}
          value={draft.branchIds}
          onChange={(branchIds) => setDraft({ ...draft, branchIds })}
        />
        <MultiSelect
          label="Warehouse"
          allLabel="All"
          options={warehouses.map((item) => ({ value: item.id, label: item.name }))}
          value={draft.warehouseIds ?? []}
          onChange={(warehouseIds) => setDraft({ ...draft, warehouseIds })}
        />
        <div className="cc-cal-filter-actions">
          <button
            type="button"
            className="cc-btn cc-btn-stroked"
            aria-label="Save Filter"
            title="Save Filter"
            onClick={() =>
              saveFilter(FILTER_KEY, { technicianIds: draft.technicianIds, branchIds: draft.branchIds, warehouseIds: draft.warehouseIds ?? [] })
                ? toast.success("Filter saved successfully.")
                : toast.error("The filter could not be saved in this browser.")
            }
          >
            <Save size={16} aria-hidden />
          </button>
          <button
            type="button"
            className="cc-btn cc-btn-stroked"
            onClick={() => {
              setDraft({ day: todayIso(), technicianIds: [], branchIds: [], warehouseIds: [] });
              setApplied(null);
            }}
          >
            Clear
          </button>
          <button type="submit" className="cc-btn">
            Search
          </button>
        </div>
      </form>
      {applied ? <MapBoard filter={applied} /> : <NoData />}
    </div>
  );
}

function MapBoard({ filter }: { filter: MapFilter }) {
  const { tenant } = useWorkspace();
  const technicians = useTechnicians();
  const resources = useResources();
  const warehouses = useWarehouses();
  const narrowed = warehouseBranches(warehouses, filter.warehouseIds ?? []);
  const truckOf = (id: string) => {
    const tech = resources.find((item) => item.id === id);
    if (!tech) return "";
    if (tech.kind === "vehicle") return tech.name;
    return tech.vehicle_id ? (resources.find((item) => item.id === tech.vehicle_id)?.name ?? "") : "";
  };
  const branchId = filter.branchIds.length === 1 ? filter.branchIds[0] : undefined;
  const routes = useQuery({
    queryKey: ["classic", "calendar", "routes", tenant.id, filter.day, branchId],
    retry: false,
    queryFn: () => fetchRoutes(tenant.id, filter.day, branchId).then(deliveryRoutes),
  });
  const positions = useQuery({
    queryKey: ["classic", "calendar", "positions", tenant.id],
    retry: false,
    refetchInterval: 60_000,
    queryFn: () => fetchPositions(tenant.id),
  });

  const wanted = (id: string, branch: string | null) =>
    (filter.technicianIds.length === 0 || filter.technicianIds.includes(id)) &&
    (filter.branchIds.length === 0 || !branch || filter.branchIds.includes(branch)) &&
    (!narrowed || !branch || narrowed.has(branch));
  const rows: TechRow[] = technicians
    .filter((item) => wanted(item.id, item.branch_id))
    .map((item) => {
      const where = (positions.data ?? []).find((position) => position.resource_id === item.id);
      return {
        id: item.id,
        name: item.name,
        latitude: where?.latitude ?? null,
        longitude: where?.longitude ?? null,
        reportedAt: where?.reported_at ?? null,
        route: (routes.data ?? []).find((route) => route.resource_id === item.id && route.status !== "cancelled") ?? null,
        truck: truckOf(item.id),
      };
    });
  const ids = rows.map((row) => row.id);

  const columns: GridColumn<TechRow>[] = [
    {
      id: "name",
      header: "Technician",
      cell: (row) => (
        <span>
          <span aria-hidden style={{ display: "inline-block", width: 10, height: 10, borderRadius: 5, background: colourOf(row.id, ids), marginRight: 6 }} />
          {row.name}
        </span>
      ),
    },
    { id: "truck", header: "Truck", value: (row) => row.truck },
    {
      id: "location",
      header: "Last Update Location",
      value: (row) => (row.latitude === null ? "" : `${row.latitude.toFixed(5)}, ${row.longitude!.toFixed(5)}`),
    },
    { id: "reportedAt", header: "Last Update", value: (row) => (row.reportedAt ? `${dateText(localOf(row.reportedAt))} ${timeText(localOf(row.reportedAt))}` : "") },
    { id: "route", header: "Route Status", value: (row) => row.route?.status_label ?? "No route" },
    { id: "stops", header: "Stops", align: "right", value: (row) => row.route?.stops.length ?? 0 },
    { id: "drive", header: "Drive Minutes", align: "right", value: (row) => row.route?.drive_minutes ?? "" },
  ];

  if (routes.isPending) {
    return (
      <p className="cc-loading" role="status">
        Loading...
      </p>
    );
  }
  if (routes.error) {
    return (
      <div className="cc-alert" data-tone="error" role="alert">
        {messageOf(routes.error)}
      </div>
    );
  }
  if (rows.length === 0) return <NoData />;

  return (
    <section className="cc-card cc-cal-section" aria-label="Technician map">
      <PositionCanvas rows={rows} ids={ids} />
      <div style={{ marginTop: 8 }}>
        <DataGrid label="Technicians" columns={columns} rows={rows} rowKey={(row) => row.id} defaultPageSize={25} />
      </div>
      {rows
        .filter((row) => row.route?.stops.length)
        .map((row) => (
          <div key={row.id} className="cc-route-map">
            <div className="cc-route-tech">
              <span aria-hidden style={{ display: "inline-block", width: 10, height: 10, borderRadius: 5, background: colourOf(row.id, ids) }} />
              {row.name} - {row.route!.status_label}
            </div>
            <ol aria-label={`${row.name}'s route`}>
              {row.route!.stops.map((stop) => (
                <li key={stop.id}>
                  <b>{timeText(stop.appointment.local_starts)}</b> {stop.title || "Stop"}
                  {stop.order_number ? ` (${stop.order_number})` : ""} - {stop.appointment.address || "No address"}{" "}
                  <span className="cc-route-muted">{stop.status_label}</span>
                </li>
              ))}
            </ol>
          </div>
        ))}
    </section>
  );
}

/** The box drawn: the positions with a margin, never smaller than about a kilometre. */
export function mapBox(points: { latitude: number; longitude: number }[]) {
  const lats = points.map((point) => point.latitude);
  const lngs = points.map((point) => point.longitude);
  const padLat = Math.max((Math.max(...lats) - Math.min(...lats)) * 0.15, 0.01);
  const padLng = Math.max((Math.max(...lngs) - Math.min(...lngs)) * 0.05, 0.01);
  const round = (value: number) => Math.round(value * 10_000) / 10_000;
  return {
    west: round(Math.max(-180, Math.min(...lngs) - padLng)),
    east: round(Math.min(180, Math.max(...lngs) + padLng)),
    south: round(Math.max(-90, Math.min(...lats) - padLat)),
    north: round(Math.min(90, Math.max(...lats) + padLat)),
  };
}

/** The technicians' last reported positions, drawn to scale on the map picture. */
function PositionCanvas({ rows, ids }: { rows: TechRow[]; ids: string[] }) {
  const { tenant } = useWorkspace();
  const placed = rows.filter((row) => row.latitude !== null && row.longitude !== null);
  const box = placed.length ? mapBox(placed.map((row) => ({ latitude: row.latitude!, longitude: row.longitude! }))) : null;
  const picture = useQuery({
    queryKey: ["classic", "calendar", "map-picture", tenant.id, box],
    enabled: box !== null,
    retry: false,
    staleTime: 10 * 60_000,
    queryFn: () => fetchMapPicture(tenant.id, box!),
  });
  const spanLat = box ? box.north - box.south : 1;
  const spanLng = box ? box.east - box.west : 1;
  const x = (lng: number) => (box ? ((lng - box.west) / spanLng) * 1000 : 0);
  const y = (lat: number) => (box ? 320 - ((lat - box.south) / spanLat) * 320 : 0);
  return (
    <div className="cc-map-canvas" aria-label="Technician positions" role="img">
      {picture.error ? (
        <span className="cc-route-muted" role="status">
          {messageOf(picture.error)}
        </span>
      ) : null}
      <svg viewBox="0 0 1000 320" preserveAspectRatio="none">
        {picture.data ? <image href={picture.data} x="0" y="0" width="1000" height="320" preserveAspectRatio="none" /> : null}
        {placed.length === 0 ? (
          <text x="500" y="160" textAnchor="middle" fill="#607d8b" fontSize="16">
            No technician has reported a position yet.
          </text>
        ) : (
          placed.map((row) => (
            <g key={row.id}>
              <circle cx={x(row.longitude!)} cy={y(row.latitude!)} r="8" fill={colourOf(row.id, ids)} stroke="#fff" strokeWidth="2" />
              <text x={x(row.longitude!) + 12} y={y(row.latitude!) + 4} fontSize="13" fill="#263238">
                {row.name}
              </text>
            </g>
          ))
        )}
      </svg>
    </div>
  );
}

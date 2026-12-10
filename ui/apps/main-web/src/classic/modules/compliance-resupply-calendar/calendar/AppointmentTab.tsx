import { useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, Save } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { Link } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchAppointments, fetchBlocks, MODE, type Appointment, type Block, type Resource } from "../../../../features/scheduling/api";
import { messageOf } from "../../../../lib/api";
import { Dialog } from "../../../components/Dialog";
import { useClassicToast } from "../../../components/Toasts";
import { useClassicAccess } from "../../../shell/access";
import { ActionDialog, AppointmentActions, AppointmentSummary, patientOf, type AppointmentAction, type Lookups } from "./AppointmentDialogs";
import { BookAppointmentDialog } from "./BookAppointmentDialog";
import { AddEventDialog, BlockInfoDialog, eventOf, type EventDraft } from "./EventDialogs";
import {
  appointmentPath,
  BREAK_COLOUR,
  CalendarTabs,
  colourOf,
  dayLabel,
  LEAVE_COLOUR,
  localOf,
  minutesOf,
  MultiSelect,
  NoData,
  readFilter,
  saveFilter,
  shiftDay,
  sundayOf,
  TAB,
  timeText,
  todayIso,
  useBranchList,
  useCalendarHeader,
  useOrdersById,
  usePatientNames,
  useResources,
  useTypes,
  weekdayOf,
  zonedToIso,
} from "./shared";

/**
 * Calendar > Appointment: the old scheduler. A filter row (Branch, User, Appointment Type,
 * Appointment Booking Type, then save filter, Clear and Search), and after Search the
 * calendar with its Day, Work Week, Week, Month and Timeline views. Clicking an
 * appointment shows its card (Patient No Show, Reassign User, Reschedule Appt., Cancel
 * Appt.); clicking an empty time opens Add Event; "Book Appointment" books from free slots.
 */

type View = "day" | "workweek" | "week" | "month" | "timeline";
const VIEWS: { id: View; label: string }[] = [
  { id: "day", label: "Day" },
  { id: "workweek", label: "Work Week" },
  { id: "week", label: "Week" },
  { id: "month", label: "Month" },
  { id: "timeline", label: "Timeline" },
];

export interface CalendarFilter {
  branchIds: string[];
  userIds: string[];
  typeIds: string[];
  modes: string[];
}

const EMPTY: CalendarFilter = { branchIds: [], userIds: [], typeIds: [], modes: [] };
const FILTER_KEY = "calendar-appointment";
const HOUR_PX = 48;
const HOUR_W = 80;
/** Statuses that are no longer on the calendar: replaced or called off. */
const HIDDEN = ["cancelled", "rescheduled"];

export function AppointmentTab() {
  const access = useClassicAccess();
  const toast = useClassicToast();
  const canBook = access.canWrite("scheduling.change");
  const resources = useResources();
  const types = useTypes();
  const branches = useBranchList();
  const [draft, setDraft] = useState<CalendarFilter>(() => ({ ...EMPTY, ...(readFilter<CalendarFilter>(FILTER_KEY) ?? {}) }));
  const [applied, setApplied] = useState<CalendarFilter | null>(null);
  const [booking, setBooking] = useState(false);

  const actions = useMemo<ReactNode>(
    () =>
      canBook ? (
        <button type="button" className="cc-btn" onClick={() => setBooking(true)}>
          Book Appointment
        </button>
      ) : null,
    [canBook],
  );
  useCalendarHeader(TAB.appointment, actions);

  const users = resources.filter((item) => item.active && (draft.branchIds.length === 0 || !item.branch_id || draft.branchIds.includes(item.branch_id)));

  return (
    <div>
      <CalendarTabs />
      <form
        className="cc-card cc-cal-filter"
        aria-label="Calendar filter"
        onSubmit={(event) => {
          event.preventDefault();
          setApplied(draft);
        }}
      >
        <MultiSelect
          label="Branch"
          allLabel="All"
          options={branches.map((item) => ({ value: item.id, label: item.name }))}
          value={draft.branchIds}
          onChange={(branchIds) => setDraft({ ...draft, branchIds })}
        />
        <MultiSelect
          label="User"
          allLabel="All"
          options={users.map((item) => ({ value: item.id, label: item.name }))}
          value={draft.userIds}
          onChange={(userIds) => setDraft({ ...draft, userIds })}
        />
        <MultiSelect
          label="Appointment Type"
          allLabel="All"
          options={types.map((item) => ({ value: item.id, label: item.name }))}
          value={draft.typeIds}
          onChange={(typeIds) => setDraft({ ...draft, typeIds })}
        />
        <MultiSelect
          label="Appointment Booking Type"
          allLabel="All"
          options={Object.entries(MODE).map(([value, label]) => ({ value, label }))}
          value={draft.modes}
          onChange={(modes) => setDraft({ ...draft, modes })}
        />
        <div className="cc-cal-filter-actions">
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
              setDraft(EMPTY);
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
      {applied ? (
        <Scheduler filter={applied} resources={resources} lookups={{ types, branchName: (id) => branches.find((item) => item.id === id)?.name ?? "" }} />
      ) : (
        <NoData text="Please search to see the result." />
      )}
      {booking ? <BookAppointmentDialog onClose={() => setBooking(false)} /> : null}
    </div>
  );
}

/** Every appointment in a range (the API gives 200 at a time). */
async function allAppointments(tenantId: string, starts: string, ends: string, branchId?: string, resourceId?: string): Promise<Appointment[]> {
  const rows: Appointment[] = [];
  for (let offset = 0; offset < 2000; offset += 200) {
    const page = await fetchAppointments(tenantId, { starts, ends, branch_id: branchId, resource_id: resourceId, limit: 200, offset });
    rows.push(...page.rows);
    if (rows.length >= page.total || page.rows.length === 0) break;
  }
  return rows;
}

function daysOf(view: View, anchor: string): string[] {
  if (view === "day" || view === "timeline") return [anchor];
  if (view === "week") return Array.from({ length: 7 }, (_, index) => shiftDay(sundayOf(anchor), index));
  if (view === "workweek") return Array.from({ length: 5 }, (_, index) => shiftDay(sundayOf(anchor), index + 1));
  const first = `${anchor.slice(0, 7)}-01`;
  const start = sundayOf(first);
  return Array.from({ length: 42 }, (_, index) => shiftDay(start, index));
}

function step(view: View, anchor: string, direction: 1 | -1): string {
  if (view === "day" || view === "timeline") return shiftDay(anchor, direction);
  if (view === "month") {
    const at = new Date(`${anchor.slice(0, 7)}-01T12:00:00`);
    at.setMonth(at.getMonth() + direction);
    return `${at.getFullYear()}-${String(at.getMonth() + 1).padStart(2, "0")}-01`;
  }
  return shiftDay(anchor, 7 * direction);
}

interface CalEvent {
  key: string;
  day: string;
  start: number;
  end: number;
  resourceId: string | null;
  title: string;
  colour: string;
  appointment?: Appointment;
  block?: Block;
}

function Scheduler({
  filter,
  resources,
  lookups,
}: {
  filter: CalendarFilter;
  resources: Resource[];
  lookups: Pick<Lookups, "types" | "branchName">;
}) {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const canBook = access.canWrite("scheduling.change");
  const canEvents = access.canWrite("scheduling.settings.change");
  const branches = useBranchList();
  const [view, setView] = useState<View>("day");
  const [anchor, setAnchor] = useState(todayIso());
  const [opened, setOpened] = useState<Appointment | null>(null);
  const [action, setAction] = useState<{ action: AppointmentAction; appointment: Appointment } | null>(null);
  const [block, setBlock] = useState<Block | null>(null);
  const [adding, setAdding] = useState<EventDraft | null>(null);

  const days = daysOf(view, anchor);
  const first = days[0]!;
  const last = days[days.length - 1]!;
  const branchId = filter.branchIds.length === 1 ? filter.branchIds[0] : undefined;
  const resourceId = filter.userIds.length === 1 ? filter.userIds[0] : undefined;
  const starts = zonedToIso(`${first}T00:00`);
  const ends = zonedToIso(`${shiftDay(last, 1)}T00:00`);

  const appointments = useQuery({
    queryKey: ["classic", "calendar", "appointments", tenant.id, starts, ends, branchId, resourceId],
    retry: false,
    queryFn: () => allAppointments(tenant.id, starts, ends, branchId, resourceId),
  });
  const blocks = useQuery({
    queryKey: ["classic", "calendar", "blocks", tenant.id, starts, ends],
    retry: false,
    queryFn: () => fetchBlocks(tenant.id, starts, ends).catch(() => [] as Block[]),
  });

  const shown = (appointments.data ?? []).filter(
    (item) =>
      !HIDDEN.includes(item.status) &&
      (filter.branchIds.length === 0 || (item.branch_id && filter.branchIds.includes(item.branch_id))) &&
      (filter.userIds.length === 0 || (item.resource_id && filter.userIds.includes(item.resource_id))) &&
      (filter.typeIds.length === 0 || (item.type_id && filter.typeIds.includes(item.type_id))) &&
      (filter.modes.length === 0 || filter.modes.includes(item.mode)),
  );
  const patients = usePatientNames(shown.map((item) => item.contact_id));
  const orders = useOrdersById(shown.map((item) => item.order_id));
  const fullLookups: Lookups = { ...lookups, resources, patients, orders };
  const resourceIds = resources.map((item) => item.id);

  const events: CalEvent[] = [];
  for (const item of shown) {
    events.push({
      key: item.id,
      day: item.local_starts.slice(0, 10),
      start: minutesOf(item.local_starts),
      end: Math.max(minutesOf(item.local_ends), minutesOf(item.local_starts) + 15),
      resourceId: item.resource_id,
      title: patientOf(item, patients),
      colour: colourOf(item.resource_id, resourceIds),
      appointment: item,
    });
  }
  for (const item of blocks.data ?? []) {
    if (!item.active) continue;
    if (item.resource_id && filter.userIds.length && !filter.userIds.includes(item.resource_id)) continue;
    if (item.branch_id && filter.branchIds.length && !filter.branchIds.includes(item.branch_id)) continue;
    const from = localOf(item.starts_at);
    const to = localOf(item.ends_at);
    const kind = eventOf(item);
    for (const day of days) {
      if (to <= `${day}T00:00` || from >= `${shiftDay(day, 1)}T00:00`) continue;
      const start = from.slice(0, 10) < day ? 0 : minutesOf(from);
      const end = to.slice(0, 10) > day ? 24 * 60 : minutesOf(to);
      events.push({
        key: `${item.id}-${day}`,
        day,
        start,
        end: Math.max(end, start + 15),
        resourceId: item.resource_id,
        title: kind === "holiday" ? `Holiday${item.reason ? ` (${item.reason})` : ""}` : item.reason || "Leave",
        colour: kind === "break" ? BREAK_COLOUR : LEAVE_COLOUR,
        block: item,
      });
    }
  }

  const open = (event: CalEvent) => {
    if (event.appointment) setOpened(event.appointment);
    else if (event.block) setBlock(event.block);
  };
  const addAt = canEvents
    ? (day: string, minutes: number, resource: string | null) => {
        const hh = (value: number) => `${String(Math.floor(value / 60)).padStart(2, "0")}:${String(value % 60).padStart(2, "0")}`;
        setAdding({ resourceId: resource ?? filter.userIds[0] ?? "", day, starts: hh(minutes), ends: hh(Math.min(minutes + 30, 23 * 60 + 59)) });
      }
    : null;

  // The users shown side by side in the day and timeline views.
  const lanes: { id: string | null; name: string }[] = (() => {
    const chosen = filter.userIds.length ? resources.filter((item) => filter.userIds.includes(item.id)) : resources.filter((item) => events.some((event) => event.resourceId === item.id && event.day === anchor));
    const list: { id: string | null; name: string }[] = chosen.map((item) => ({ id: item.id, name: item.name }));
    if (events.some((event) => event.day === anchor && (!event.resourceId || !list.some((lane) => lane.id === event.resourceId)))) list.push({ id: null, name: "Not assigned" });
    return list.length ? list : [{ id: null, name: "All Users" }];
  })();

  const visible = events.filter((event) => days.includes(event.day));
  const startHour = Math.min(7, ...visible.map((event) => Math.floor(event.start / 60)));
  const endHour = Math.max(19, ...visible.map((event) => Math.ceil(event.end / 60)));

  const rangeText =
    view === "month"
      ? new Date(`${anchor.slice(0, 7)}-01T12:00:00`).toLocaleDateString("en-US", { month: "long", year: "numeric" })
      : days.length === 1
        ? dayLabel(first, true)
        : `${dayLabel(first)} - ${dayLabel(last)}`;

  const laneOf = (event: CalEvent, lane: string | null) => (lane === null ? !event.resourceId || !lanes.some((item) => item.id === event.resourceId) || lanes.length === 1 : event.resourceId === lane);

  return (
    <section className="cc-card cc-cal-section" aria-label="Calendar">
      <div className="cc-cal-toolbar">
        <button type="button" className="cc-icon-button" aria-label="Previous" onClick={() => setAnchor(step(view, anchor, -1))}>
          <ChevronLeft size={18} aria-hidden />
        </button>
        <button type="button" className="cc-icon-button" aria-label="Next" onClick={() => setAnchor(step(view, anchor, 1))}>
          <ChevronRight size={18} aria-hidden />
        </button>
        <span className="cc-cal-range">{rangeText}</span>
        <input type="date" aria-label="Go to date" value={anchor} onChange={(event) => event.target.value && setAnchor(event.target.value)} />
        <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setAnchor(todayIso())}>
          Today
        </button>
        <div className="cc-cal-views" role="group" aria-label="View">
          {VIEWS.map((item) => (
            <button key={item.id} type="button" aria-pressed={view === item.id} onClick={() => setView(item.id)}>
              {item.label}
            </button>
          ))}
        </div>
      </div>
      {appointments.error ? (
        <div className="cc-alert" data-tone="error" role="alert">
          {messageOf(appointments.error)}
        </div>
      ) : appointments.isPending ? (
        <p className="cc-loading" role="status">
          Loading...
        </p>
      ) : view === "month" ? (
        <MonthView
          days={days}
          month={anchor.slice(0, 7)}
          events={events}
          onOpen={open}
          onDay={(day) => {
            setAnchor(day);
            setView("day");
          }}
        />
      ) : view === "timeline" ? (
        <TimelineView day={anchor} lanes={lanes} events={events} startHour={startHour} endHour={endHour} laneOf={laneOf} onOpen={open} onAdd={addAt} />
      ) : (
        <TimeGrid
          columns={
            view === "day"
              ? lanes.map((lane) => ({ key: lane.id ?? "none", head: lane.name, sub: undefined as string | undefined, day: anchor, lane: lane.id, match: (event: CalEvent) => event.day === anchor && laneOf(event, lane.id) }))
              : days.map((day) => ({ key: day, head: dayLabel(day), sub: undefined as string | undefined, day, lane: null as string | null, match: (event: CalEvent) => event.day === day }))
          }
          events={events}
          startHour={startHour}
          endHour={endHour}
          onOpen={open}
          onAdd={addAt}
        />
      )}
      {opened ? (
        <Dialog title="Appointment" onClose={() => setOpened(null)} width={600}>
          <AppointmentSummary appointment={opened} lookups={fullLookups} />
          {canBook ? (
            <AppointmentActions
              appointment={opened}
              onAction={(next) => {
                setAction({ action: next, appointment: opened });
                setOpened(null);
              }}
              extra={
                <Link className="cc-btn cc-btn-stroked" to={appointmentPath(opened.id)}>
                  Open
                </Link>
              }
            />
          ) : (
            <div className="cc-cal-actions">
              <Link className="cc-btn cc-btn-stroked" to={appointmentPath(opened.id)}>
                Open
              </Link>
            </div>
          )}
        </Dialog>
      ) : null}
      {action ? <ActionDialog action={action.action} appointment={action.appointment} lookups={fullLookups} onClose={() => setAction(null)} /> : null}
      {block ? <BlockInfoDialog block={block} resources={resources} canChange={canEvents} onClose={() => setBlock(null)} /> : null}
      {adding ? <AddEventDialog draft={adding} resources={resources} branches={branches} onClose={() => setAdding(null)} /> : null}
    </section>
  );
}

function EventButton({ event, style, onOpen }: { event: CalEvent; style?: React.CSSProperties; onOpen: (event: CalEvent) => void }) {
  const from = `${String(Math.floor(event.start / 60)).padStart(2, "0")}:${String(event.start % 60).padStart(2, "0")}`;
  const to = `${String(Math.floor(Math.min(event.end, 1439) / 60)).padStart(2, "0")}:${String(Math.min(event.end, 1439) % 60).padStart(2, "0")}`;
  return (
    <button
      type="button"
      className="cc-cal-event"
      style={{ background: event.colour, ...style }}
      title={`${event.title} ${timeText(from)} - ${timeText(to)}`}
      onClick={(click) => {
        click.stopPropagation();
        onOpen(event);
      }}
    >
      <strong>{event.title}</strong>
      <span>
        {timeText(from)} – {timeText(to)}
      </span>
    </button>
  );
}

/** Side by side lanes for overlapping events in one column. */
function layout(events: CalEvent[]): Map<string, { lane: number; of: number }> {
  const sorted = [...events].sort((a, b) => a.start - b.start || b.end - a.end);
  const out = new Map<string, { lane: number; of: number }>();
  let cluster: CalEvent[] = [];
  let clusterEnd = -1;
  let ends: number[] = [];
  const flush = () => {
    for (const item of cluster) out.get(item.key)!.of = ends.length;
    cluster = [];
    ends = [];
  };
  for (const event of sorted) {
    if (event.start >= clusterEnd) flush();
    let lane = ends.findIndex((end) => end <= event.start);
    if (lane < 0) {
      lane = ends.length;
      ends.push(event.end);
    } else ends[lane] = event.end;
    out.set(event.key, { lane, of: 1 });
    cluster.push(event);
    clusterEnd = Math.max(clusterEnd, event.end);
  }
  flush();
  return out;
}

function TimeGrid({
  columns,
  events,
  startHour,
  endHour,
  onOpen,
  onAdd,
}: {
  columns: { key: string; head: string; sub?: string; day: string; lane: string | null; match: (event: CalEvent) => boolean }[];
  events: CalEvent[];
  startHour: number;
  endHour: number;
  onOpen: (event: CalEvent) => void;
  onAdd: ((day: string, minutes: number, resource: string | null) => void) | null;
}) {
  const hours = Array.from({ length: endHour - startHour }, (_, index) => startHour + index);
  const height = hours.length * HOUR_PX;
  return (
    <div className="cc-cal-grid" role="grid" aria-label="Schedule" style={{ gridTemplateColumns: `64px repeat(${columns.length}, minmax(140px, 1fr))` }}>
      <div className="cc-cal-head" />
      {columns.map((column) => (
        <div key={column.key} className="cc-cal-head" role="columnheader">
          {column.head}
        </div>
      ))}
      <div className="cc-cal-times" style={{ height }}>
        {hours.map((hour, index) => (
          <span key={hour} className="cc-cal-time" style={{ top: index * HOUR_PX + 2 }}>
            {timeText(`${String(hour).padStart(2, "0")}:00`)}
          </span>
        ))}
      </div>
      {columns.map((column) => {
        const mine = events.filter(column.match);
        const placed = layout(mine);
        return (
          <div key={column.key} className="cc-cal-col" style={{ height }}>
            {hours.flatMap((hour) =>
              [0, 30].map((minute) => {
                const label = `${column.head} ${timeText(`${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}`)}`;
                return onAdd ? (
                  <button
                    key={`${hour}-${minute}`}
                    type="button"
                    className={`cc-cal-cell${minute === 30 ? " cc-cal-hour" : ""}`}
                    style={{ height: HOUR_PX / 2 }}
                    aria-label={`Add Event ${label}`}
                    onClick={() => onAdd(column.day, hour * 60 + minute, column.lane)}
                  />
                ) : (
                  <div key={`${hour}-${minute}`} className={`cc-cal-cell${minute === 30 ? " cc-cal-hour" : ""}`} style={{ height: HOUR_PX / 2 }} />
                );
              }),
            )}
            {mine.map((event) => {
              const spot = placed.get(event.key) ?? { lane: 0, of: 1 };
              const top = Math.max(0, ((event.start - startHour * 60) / 60) * HOUR_PX);
              const bottom = Math.min(height, ((event.end - startHour * 60) / 60) * HOUR_PX);
              return (
                <EventButton
                  key={event.key}
                  event={event}
                  onOpen={onOpen}
                  style={{ top, height: Math.max(18, bottom - top - 1), left: `calc(${(spot.lane / spot.of) * 100}% + 2px)`, right: "auto", width: `calc(${100 / spot.of}% - 4px)` }}
                />
              );
            })}
          </div>
        );
      })}
    </div>
  );
}

function TimelineView({
  day,
  lanes,
  events,
  startHour,
  endHour,
  laneOf,
  onOpen,
  onAdd,
}: {
  day: string;
  lanes: { id: string | null; name: string }[];
  events: CalEvent[];
  startHour: number;
  endHour: number;
  laneOf: (event: CalEvent, lane: string | null) => boolean;
  onOpen: (event: CalEvent) => void;
  onAdd: ((day: string, minutes: number, resource: string | null) => void) | null;
}) {
  const hours = Array.from({ length: endHour - startHour }, (_, index) => startHour + index);
  const width = hours.length * HOUR_W;
  return (
    <div className="cc-cal-timeline" role="grid" aria-label="Timeline" style={{ gridTemplateColumns: `160px ${width}px` }}>
      <div className="cc-cal-head">Users</div>
      <div className="cc-cal-head" style={{ display: "flex", padding: 0 }}>
        {hours.map((hour) => (
          <span key={hour} style={{ width: HOUR_W, borderLeft: "1px solid var(--cc-grid-border)", padding: "6px 2px" }}>
            {timeText(`${String(hour).padStart(2, "0")}:00`)}
          </span>
        ))}
      </div>
      {lanes.map((lane) => (
        <TimelineLane key={lane.id ?? "none"} lane={lane} day={day} width={width} hours={hours} events={events.filter((event) => event.day === day && laneOf(event, lane.id))} startHour={startHour} onOpen={onOpen} onAdd={onAdd} />
      ))}
    </div>
  );
}

function TimelineLane({
  lane,
  day,
  width,
  hours,
  events,
  startHour,
  onOpen,
  onAdd,
}: {
  lane: { id: string | null; name: string };
  day: string;
  width: number;
  hours: number[];
  events: CalEvent[];
  startHour: number;
  onOpen: (event: CalEvent) => void;
  onAdd: ((day: string, minutes: number, resource: string | null) => void) | null;
}) {
  return (
    <>
      <div className="cc-cal-lane-name">{lane.name}</div>
      <div className="cc-cal-lane" style={{ width, display: "flex" }}>
        {hours.map((hour) =>
          onAdd ? (
            <button
              key={hour}
              type="button"
              className="cc-cal-cell"
              style={{ width: HOUR_W, borderRight: "1px dotted #e0e0e0", borderBottom: 0 }}
              aria-label={`Add Event ${lane.name} ${timeText(`${String(hour).padStart(2, "0")}:00`)}`}
              onClick={() => onAdd(day, hour * 60, lane.id)}
            />
          ) : (
            <div key={hour} style={{ width: HOUR_W, borderRight: "1px dotted #e0e0e0" }} />
          ),
        )}
        {events.map((event) => (
          <EventButton
            key={event.key}
            event={event}
            onOpen={onOpen}
            style={{ left: ((event.start - startHour * 60) / 60) * HOUR_W, width: Math.max(40, ((event.end - event.start) / 60) * HOUR_W - 2) }}
          />
        ))}
      </div>
    </>
  );
}

function MonthView({
  days,
  month,
  events,
  onOpen,
  onDay,
}: {
  days: string[];
  month: string;
  events: CalEvent[];
  onOpen: (event: CalEvent) => void;
  onDay: (day: string) => void;
}) {
  const names = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  return (
    <div className="cc-cal-month" role="grid" aria-label="Month">
      {names.map((name) => (
        <div key={name} className="cc-cal-head" role="columnheader">
          {name}
        </div>
      ))}
      {days.map((day) => {
        const mine = events.filter((event) => event.day === day).sort((a, b) => a.start - b.start);
        return (
          <div key={day} className="cc-cal-month-day" data-other={day.slice(0, 7) !== month} data-weekday={weekdayOf(day)}>
            <span>{Number(day.slice(8, 10))}</span>
            {mine.slice(0, 3).map((event) => (
              <EventButton key={event.key} event={event} onOpen={onOpen} style={{ position: "static", display: "block", width: "100%", marginBottom: 2 }} />
            ))}
            {mine.length > 3 ? (
              <button type="button" className="cc-nav-link" onClick={() => onDay(day)}>
                +{mine.length - 3} more
              </button>
            ) : null}
          </div>
        );
      })}
    </div>
  );
}

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  fetchResources: vi.fn(),
  fetchTypes: vi.fn(),
  fetchAppointments: vi.fn(),
  fetchBlocks: vi.fn(),
  fetchAppointment: vi.fn(),
  fetchAppointmentHistory: vi.fn(),
  fetchSlots: vi.fn(),
  bookAppointment: vi.fn(),
  moveAppointment: vi.fn(),
  addBlock: vi.fn(),
  fetchQueue: vi.fn(),
  fetchRoutes: vi.fn(),
  planRoute: vi.fn(),
  addStops: vi.fn(),
  fetchCapacity: vi.fn(),
  fetchPositions: vi.fn(),
  fetchSuggestions: vi.fn(),
  fetchContact: vi.fn(),
  fetchContacts: vi.fn(),
  fetchOrder: vi.fn(),
  fetchOrders: vi.fn(),
  fetchBranches: vi.fn(),
  fetchPersonAccess: vi.fn(),
  fetchLocations: vi.fn(),
  getLists: vi.fn(),
  addOrder: vi.fn(),
  addNote: vi.fn(),
  addTransfers: vi.fn(),
  fetchMapPicture: vi.fn(),
  addHourException: vi.fn(),
  changeBlock: vi.fn(),
  removeBlock: vi.fn(),
}));

vi.mock("@connect/api-contracts", async (original) => ({
  ...(await original<typeof import("@connect/api-contracts")>()),
  getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet: api.getLists,
}));
vi.mock("../../../../features/inventory/api", async (original) => ({
  ...(await original<typeof import("../../../../features/inventory/api")>()),
  fetchLocations: api.fetchLocations,
}));
vi.mock("../../../../features/workqueue/api", async (original) => ({
  ...(await original<typeof import("../../../../features/workqueue/api")>()),
  addNote: api.addNote,
}));

vi.mock("../../../../app/WorkspaceContext", () => ({
  useWorkspace: () => ({
    tenant: { id: "t1", name: "Example Medical", role: "owner", lifecycle_status: "active" },
    tenants: [],
    select: vi.fn(),
    canManage: true,
  }),
}));
vi.mock("../../../../app/session", () => ({
  useSession: () => ({ session: { user: { id: "u1", email: "avery@example.test", full_name: "Avery Example" }, tenants: [] } }),
}));
vi.mock("../../../../features/scheduling/api", async (original) => ({
  ...(await original<typeof import("../../../../features/scheduling/api")>()),
  fetchResources: api.fetchResources,
  fetchTypes: api.fetchTypes,
  fetchAppointments: api.fetchAppointments,
  fetchBlocks: api.fetchBlocks,
  fetchAppointment: api.fetchAppointment,
  fetchAppointmentHistory: api.fetchAppointmentHistory,
  fetchSlots: api.fetchSlots,
  bookAppointment: api.bookAppointment,
  moveAppointment: api.moveAppointment,
  addBlock: api.addBlock,
  changeBlock: api.changeBlock,
  removeBlock: api.removeBlock,
}));
vi.mock("../../../../features/scheduling/routesApi", async (original) => ({
  ...(await original<typeof import("../../../../features/scheduling/routesApi")>()),
  fetchQueue: api.fetchQueue,
  fetchRoutes: api.fetchRoutes,
  planRoute: api.planRoute,
  addStops: api.addStops,
  fetchCapacity: api.fetchCapacity,
  fetchPositions: api.fetchPositions,
  fetchSuggestions: api.fetchSuggestions,
  addTransfers: api.addTransfers,
  fetchMapPicture: api.fetchMapPicture,
  addHourException: api.addHourException,
}));
vi.mock("../../../../features/contacts/api", async (original) => ({
  ...(await original<typeof import("../../../../features/contacts/api")>()),
  fetchContact: api.fetchContact,
  fetchContacts: api.fetchContacts,
}));
vi.mock("../../../../features/orders/api", async (original) => ({
  ...(await original<typeof import("../../../../features/orders/api")>()),
  fetchOrder: api.fetchOrder,
  fetchOrders: api.fetchOrders,
  addOrder: api.addOrder,
}));
vi.mock("../../../../features/workspace/api", async (original) => ({
  ...(await original<typeof import("../../../../features/workspace/api")>()),
  fetchBranches: api.fetchBranches,
  fetchPersonAccess: api.fetchPersonAccess,
}));

import { ApiError } from "../../../../lib/api";
import { ConfirmProvider } from "../../../components/Dialog";
import { ClassicToastProvider } from "../../../components/Toasts";
import { AppointmentDetailPage } from "./AppointmentDetailPage";
import { AppointmentTab } from "./AppointmentTab";
import { endOf } from "./AppointmentDialogs";
import { BookAppointmentDialog } from "./BookAppointmentDialog";
import { AddEventDialog, BlockInfoDialog, repeatDays } from "./EventDialogs";
import { MapTab, mapBox } from "./MapTab";
import { calendarPages, CALENDAR } from "./pages";
import { RoutingTab } from "./RoutingTab";

const DAY = "2026-12-03";

const appointment = (over: Record<string, unknown> = {}) => ({
  id: "a1",
  record_type: "order",
  record_id: "o1",
  order_id: "o1",
  contact_id: "c1",
  type_id: "ty1",
  mode: "delivery",
  purpose: "",
  branch_id: "b1",
  resource_id: "r1",
  starts_at: `${DAY}T14:00:00Z`,
  ends_at: `${DAY}T14:30:00Z`,
  time_zone: "America/New_York",
  local_starts: `${DAY}T09:00`,
  local_ends: `${DAY}T09:30`,
  status: "booked",
  address: "1 Main St, Springfield",
  reminder: true,
  booked_origin: "person",
  booked_by: "u1",
  booked_by_module: "",
  decided_at: null,
  decided_by: null,
  rescheduled_from: null,
  rescheduled_to: null,
  reminder_sent_at: null,
  created_at: "",
  updated_at: "",
  source: "",
  ...over,
});

const resource = (id: string, name: string) => ({
  id,
  name,
  kind: "person",
  branch_id: "b1",
  capacity: 1,
  user_id: null,
  active: true,
  created_at: "",
  updated_at: "",
  source: "",
  feed_ref: "",
});

function ready() {
  api.fetchResources.mockResolvedValue({ rows: [resource("r1", "Dana Driver"), resource("r2", "Sam Tech")], total: 2 });
  api.fetchTypes.mockResolvedValue([{ id: "ty1", code: "setup", name: "CPAP Setup", minutes: 30, buffer_minutes: 0, resource_kinds: ["person"], mode: "delivery", active: true, created_at: "", updated_at: "" }]);
  api.fetchAppointments.mockResolvedValue({ rows: [appointment()], total: 1 });
  api.fetchBlocks.mockResolvedValue([]);
  api.fetchContact.mockResolvedValue({ id: "c1", first_name: "Avery", last_name: "Patient", middle_name: "" });
  api.fetchOrder.mockResolvedValue({ id: "o1", number: "1001", order_type: "setup", status: "open", branch_id: "b1", created_at: `${DAY}T08:00:00Z` });
  api.fetchBranches.mockResolvedValue([{ id: "b1", name: "Main Branch", time_zone: "America/Chicago" }]);
  api.fetchPersonAccess.mockRejectedValue(new Error("no"));
  api.moveAppointment.mockResolvedValue(appointment({ status: "cancelled" }));
  api.fetchLocations.mockResolvedValue([
    { id: "w1", code: "WH1", name: "North Warehouse", kind: "warehouse", branch_id: "b1", active: true },
    { id: "v1", code: "TRK1", name: "Truck stock", kind: "vehicle", branch_id: "b1", active: true },
  ]);
  api.getLists.mockImplementation((_tenant: string, params: { owner: string }) =>
    Promise.resolve({
      lists:
        params.owner === "orders"
          ? [{ key: "order_type", options: [{ code: "CP", label: "CPAP", active: true }] }]
          : [
              { key: "cancel_reason", options: [{ code: "PATREQ", label: "Patient request", active: true }] },
              { key: "event_reason", options: [{ code: "VAC", label: "Vacation", active: true }] },
            ],
    }),
  );
}

function show(children: ReactNode, path = "/") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <ClassicToastProvider>
          <ConfirmProvider>
            <div className="ca-classic">{children}</div>
          </ConfirmProvider>
        </ClassicToastProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeAll(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(`${DAY}T12:00:00`));
});

afterAll(() => {
  vi.useRealTimers();
});

// The first test of each group waits for the lazy screens to compile.
vi.setConfig({ testTimeout: 30_000 });

afterEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
});

describe("classic Calendar pages", { timeout: 60_000 }, () => {
  it("registers every old tab with a real page under /classic/calendar", () => {
    expect(calendarPages.map((page) => page.path)).toEqual([
      `${CALENDAR}/appointment`,
      `${CALENDAR}/routingTab`,
      `${CALENDAR}/mapTab`,
      `${CALENDAR}/appointment/:appointmentId`,
    ]);
    expect(calendarPages.every((page) => page.lazy && !page.component)).toBe(true);
    expect(calendarPages[3]!.newPath).toBe("/app/scheduling/appointments/:appointmentId");
  });
});

describe("Calendar > Appointment", { timeout: 60_000 }, () => {
  it("shows the tabs and filter, loads the day after Search, and cancels an appointment", async () => {
    ready();
    show(<AppointmentTab />);
    const tabs = screen.getByRole("navigation", { name: "Calendar" });
    expect(within(tabs).getByRole("link", { name: "Appointment" })).toBeTruthy();
    expect(within(tabs).getByRole("link", { name: "Route Planning" })).toBeTruthy();
    expect(within(tabs).getByRole("link", { name: "Map" })).toBeTruthy();
    expect(screen.getByText("Please search to see the result.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Appointment Booking Type" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    const event = await screen.findByRole("button", { name: /Avery Patient/ }, { timeout: 10_000 });
    expect(api.fetchAppointments).toHaveBeenCalledWith("t1", expect.objectContaining({ limit: 200, offset: 0 }));
    expect(screen.getByRole("columnheader", { name: "Dana Driver" })).toBeTruthy();

    fireEvent.click(event);
    const card = await screen.findByRole("dialog", { name: "Appointment" });
    expect(within(card).getByText("Dana Driver")).toBeTruthy();
    expect(await within(card).findByRole("link", { name: "1001" })).toBeTruthy();
    fireEvent.click(within(card).getByRole("button", { name: "Cancel Appt." }));

    const cancel = await screen.findByRole("dialog", { name: "Cancel Order Appointment" });
    fireEvent.click(within(cancel).getByRole("button", { name: "Save" }));
    expect(await within(cancel).findByText("Notes are required.")).toBeTruthy();
    fireEvent.change(within(cancel).getByLabelText(/Notes/), { target: { value: "Patient asked to cancel" } });
    await within(cancel).findByRole("option", { name: "Patient request" });
    fireEvent.change(within(cancel).getByLabelText("Cancel Reason"), { target: { value: "PATREQ" } });
    fireEvent.click(within(cancel).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.moveAppointment).toHaveBeenCalledWith("t1", "a1", "cancelled", "Patient request: Patient asked to cancel"));
    expect(await screen.findByText("Appointment cancelled successfully.")).toBeTruthy();
  });

  it("switches to the week view", async () => {
    ready();
    show(<AppointmentTab />);
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    await screen.findByRole("button", { name: /Avery Patient/ }, { timeout: 10_000 });
    fireEvent.click(screen.getByRole("button", { name: "Week" }));
    expect(await screen.findByRole("columnheader", { name: /Thu/ })).toBeTruthy();
  });
});

describe("Book Appointment", { timeout: 60_000 }, () => {
  it("books a free slot for a patient's order", async () => {
    ready();
    api.fetchContacts.mockResolvedValue({ rows: [{ id: "c1", first_name: "Avery", last_name: "Patient", middle_name: "" }], total: 1 });
    api.fetchOrders.mockResolvedValue({ rows: [{ id: "o1", number: "1001", order_type: "setup", status: "open", branch_id: "b1", created_at: `${DAY}T08:00:00Z` }], total: 1 });
    api.fetchSlots.mockResolvedValue({ rows: [{ resource_id: "r1", starts_at: `${DAY}T15:00:00Z`, ends_at: `${DAY}T15:30:00Z`, seats_left: 1 }], total: 1 });
    api.bookAppointment.mockResolvedValue(appointment());
    const onClose = vi.fn();
    show(<BookAppointmentDialog onClose={onClose} />);

    const dialog = screen.getByRole("dialog", { name: "Book Appointment" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Next" }));
    expect(await within(dialog).findByText("Appointment Type is required.")).toBeTruthy();

    await within(dialog).findByRole("option", { name: "CPAP Setup" });
    fireEvent.change(within(dialog).getByLabelText(/Appointment Type/), { target: { value: "ty1" } });
    fireEvent.change(within(dialog).getByLabelText("Search Patient"), { target: { value: "Avery" } });
    await within(dialog).findByRole("option", { name: "Avery Patient" });
    fireEvent.change(within(dialog).getByLabelText(/^Patient/), { target: { value: "c1" } });
    fireEvent.click(await within(dialog).findByRole("radio", { name: /1001/ }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Next" }));

    fireEvent.click(within(dialog).getByRole("button", { name: /Resource/ }));
    fireEvent.click(within(dialog).getByRole("checkbox", { name: "Dana Driver" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Search" }));
    await waitFor(() => expect(dialog.querySelector(".cc-slot")).toBeTruthy());
    fireEvent.click(dialog.querySelector(".cc-slot")!);
    fireEvent.click(within(screen.getByRole("region", { name: "Book Appointment" })).getByRole("button", { name: "Book" }));
    await waitFor(() =>
      expect(api.bookAppointment).toHaveBeenCalledWith(
        "t1",
        expect.objectContaining({ record_type: "order", record_id: "o1", type_id: "ty1", resource_id: "r1", contact_id: "c1", order_id: "o1", starts_at: `${DAY}T15:00:00Z` }),
      ),
    );
    await waitFor(() => expect(onClose).toHaveBeenCalledWith(true));
    expect((within(dialog).getByLabelText("Facility Timezone") as HTMLInputElement).value).toBe("America/Chicago");
  });

  it("creates a new order with its type and note, and books on it", async () => {
    ready();
    api.fetchContacts.mockResolvedValue({ rows: [{ id: "c1", first_name: "Avery", last_name: "Patient", middle_name: "" }], total: 1 });
    api.fetchOrders.mockResolvedValue({ rows: [], total: 0 });
    api.fetchSlots.mockResolvedValue({ rows: [{ resource_id: "r1", starts_at: `${DAY}T15:00:00Z`, ends_at: `${DAY}T15:30:00Z`, seats_left: 1 }], total: 1 });
    api.addOrder.mockResolvedValue({ id: "o9", number: "1009", order_type: "CP", status: "open", branch_id: "b1", created_at: "" });
    api.addNote.mockResolvedValue({});
    api.bookAppointment.mockResolvedValue(appointment());
    show(<BookAppointmentDialog onClose={vi.fn()} />);
    const dialog = screen.getByRole("dialog", { name: "Book Appointment" });
    await within(dialog).findByRole("option", { name: "CPAP Setup" });
    fireEvent.change(within(dialog).getByLabelText(/Appointment Type/), { target: { value: "ty1" } });
    fireEvent.change(within(dialog).getByLabelText("Search Patient"), { target: { value: "Avery" } });
    await within(dialog).findByRole("option", { name: "Avery Patient" });
    fireEvent.change(within(dialog).getByLabelText(/^Patient/), { target: { value: "c1" } });
    fireEvent.click(within(dialog).getByRole("radio", { name: "Create New Order" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Next" }));
    expect(await within(dialog).findByText("Order Type is required.")).toBeTruthy();
    await within(dialog).findByRole("option", { name: "CPAP" });
    fireEvent.change(within(dialog).getByLabelText(/Order Type/), { target: { value: "CP" } });
    fireEvent.change(within(dialog).getByLabelText("Note"), { target: { value: "Bring the humidifier" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Next" }));
    fireEvent.click(within(dialog).getByRole("button", { name: /Resource/ }));
    fireEvent.click(within(dialog).getByRole("checkbox", { name: "Dana Driver" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Search" }));
    await waitFor(() => expect(dialog.querySelector(".cc-slot")).toBeTruthy());
    fireEvent.click(dialog.querySelector(".cc-slot")!);
    const panel = screen.getByRole("region", { name: "Book Appointment" });
    expect(within(panel).getByText("New order - CPAP")).toBeTruthy();
    fireEvent.click(within(panel).getByRole("button", { name: "Book" }));
    await waitFor(() => expect(api.addOrder).toHaveBeenCalledWith("t1", { contact_id: "c1", order_type: "CP", branch_id: "b1" }));
    expect(api.addNote).toHaveBeenCalledWith("t1", { record_type: "order", record_id: "o9", text: "Bring the humidifier" });
    await waitFor(() => expect(api.bookAppointment).toHaveBeenCalledWith("t1", expect.objectContaining({ record_type: "order", record_id: "o9", order_id: "o9" })));
  });
});

describe("Reschedule end time and repeats", () => {
  it("keeps the appointment's length and repeats up to the last day", () => {
    expect(endOf(appointment() as never, "10:15")).toBe("10:45");
    expect(endOf(null, "10:15")).toBe("");
    expect(repeatDays("2026-12-03", 7, "2026-12-20")).toEqual(["2026-12-03", "2026-12-10", "2026-12-17"]);
    expect(repeatDays("2026-12-03", 1, "2027-12-03")).toHaveLength(60);
    expect(mapBox([{ latitude: 39.78, longitude: -89.65 }])).toEqual({ west: -89.66, east: -89.64, south: 39.77, north: 39.79 });
  });
});

describe("Calendar events", { timeout: 60_000 }, () => {
  it("adds working hours kept for a booking type with their own seats, every week", async () => {
    ready();
    api.addHourException.mockResolvedValue({});
    const onClose = vi.fn();
    show(
      <AddEventDialog
        draft={{ resourceId: "r1", day: DAY, starts: "09:00", ends: "12:00" }}
        resources={[resource("r1", "Dana Driver")] as never}
        branches={[{ id: "b1", name: "Main Branch" }] as never}
        onClose={onClose}
      />,
    );
    const dialog = screen.getByRole("dialog", { name: "Add Event" });
    expect((within(dialog).getByLabelText("Max Booking Per Slot") as HTMLInputElement).disabled).toBe(true);
    fireEvent.change(within(dialog).getAllByLabelText(/^Event/)[0]!, { target: { value: "working" } });
    await within(dialog).findByRole("option", { name: "CPAP Setup" });
    fireEvent.change(within(dialog).getByLabelText("Appointment Booking Type"), { target: { value: "ty1" } });
    await within(dialog).findByRole("option", { name: "Vacation" });
    fireEvent.change(within(dialog).getByLabelText("Event Reason"), { target: { value: "VAC" } });
    fireEvent.change(within(dialog).getByLabelText("Max Booking Per Slot"), { target: { value: "2" } });
    fireEvent.click(within(dialog).getByRole("checkbox", { name: "Repeat" }));
    fireEvent.change(within(dialog).getByLabelText(/Repeat Until/), { target: { value: "2026-12-10" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.addHourException).toHaveBeenCalledTimes(2));
    expect(api.addHourException).toHaveBeenCalledWith("t1", "resources", "r1", { day: DAY, stretches: [{ starts: "09:00", ends: "12:00" }], reason: "Vacation", capacity: 2, type_ids: ["ty1"] });
    expect(api.addHourException).toHaveBeenCalledWith("t1", "resources", "r1", expect.objectContaining({ day: "2026-12-10" }));
    await waitFor(() => expect(onClose).toHaveBeenCalledWith(true));
  });

  it("edits time off to another time", async () => {
    ready();
    api.changeBlock.mockResolvedValue({});
    const onClose = vi.fn();
    const block = {
      id: "bl1",
      kind: "time_off",
      branch_id: null,
      resource_id: "r1",
      starts_at: `${DAY}T17:00:00Z`,
      ends_at: `${DAY}T18:00:00Z`,
      reason: "Break: lunch",
      active: true,
      created_by: null,
      created_at: "",
      removed_at: null,
      removed_by: null,
      yearly: false,
      series_id: null,
    };
    show(<BlockInfoDialog block={block} resources={[resource("r1", "Dana Driver")] as never} canChange onClose={onClose} />);
    fireEvent.click(screen.getByRole("button", { name: "Edit Event" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit Event" });
    expect((within(dialog).getByLabelText("Note") as HTMLTextAreaElement).value).toBe("lunch");
    fireEvent.change(within(dialog).getByLabelText(/Start Time/), { target: { value: "13:00" } });
    fireEvent.change(within(dialog).getByLabelText(/End Time/), { target: { value: "14:00" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.changeBlock).toHaveBeenCalledWith("t1", "bl1", expect.objectContaining({ reason: "Break: lunch" })));
    const sent = api.changeBlock.mock.calls[0]![2] as { starts_at: string; ends_at: string };
    expect(new Date(sent.ends_at).getTime() - new Date(sent.starts_at).getTime()).toBe(3_600_000);
    await waitFor(() => expect(onClose).toHaveBeenCalled());
  });
});

describe("Calendar > Route Planning", { timeout: 60_000 }, () => {
  function routing() {
    ready();
    api.fetchQueue.mockResolvedValue({ appointments: [appointment({ id: "q1", resource_id: null })], transfers: [], served_from: [] });
    api.fetchRoutes.mockResolvedValue([]);
    api.planRoute.mockResolvedValue({ id: "route1", resource_id: "r2", stops: [] });
    api.addStops.mockResolvedValue({});
  }

  it("routes a delivery from the queue to a technician", async () => {
    routing();
    show(<RoutingTab />);
    fireEvent.click(screen.getByRole("button", { name: /^Warehouse/ }));
    expect(await screen.findByRole("checkbox", { name: "North Warehouse" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    const queue = await screen.findByRole("region", { name: "Routing Queue" }, { timeout: 10_000 });
    expect(await within(queue).findByRole("link", { name: "Avery Patient" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Route" }));
    expect(await screen.findByText("At least one order / inventory transfer must be selected")).toBeTruthy();
    expect(screen.getByText("At least one Technician must be selected")).toBeTruthy();

    fireEvent.click(within(queue).getByRole("checkbox", { name: /Select Avery Patient/ }));
    const routed = screen.getByRole("region", { name: "Routed Orders" });
    fireEvent.click(within(routed).getByRole("checkbox", { name: "Select Sam Tech" }));
    fireEvent.click(screen.getByRole("button", { name: "Route" }));
    await waitFor(() => expect(api.planRoute).toHaveBeenCalledWith("t1", DAY, "r2"));
    await waitFor(() => expect(api.addStops).toHaveBeenCalledWith("t1", "route1", ["q1"]));
    expect(await screen.findByText("Orders routed successfully.")).toBeTruthy();
  });

  it("shows the list view grid", async () => {
    routing();
    show(<RoutingTab />);
    fireEvent.click(screen.getByRole("button", { name: "Switch to List View" }));
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    const grid = await screen.findByRole("table", { name: "Route planning" }, { timeout: 10_000 });
    expect(within(grid).getByText("Routing Queue")).toBeTruthy();
    expect(within(grid).getByRole("columnheader", { name: /Order Status/ })).toBeTruthy();
  });

  it("shows where deliveries go out from and routes an inventory transfer", async () => {
    routing();
    const place = (id: string, name: string) => ({ location_id: id, name, address: "", branch_id: "b1" });
    api.fetchQueue.mockResolvedValue({
      appointments: [appointment({ id: "q1", resource_id: null })],
      transfers: [{ id: "tr1", number: "T-7", status: "requested", source: place("w1", "North Warehouse"), destination: place("w2", "South Warehouse"), units: 3, lines: 1, requested_at: "" }],
      served_from: [{ appointment_id: "q1", places: [place("w1", "North Warehouse")] }],
    });
    api.addTransfers.mockResolvedValue({});
    show(<RoutingTab />);
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    const queue = await screen.findByRole("region", { name: "Routing Queue" }, { timeout: 10_000 });
    expect(await within(queue).findByText("Inventory Transfer T-7")).toBeTruthy();
    expect(within(queue).getAllByText("North Warehouse").length).toBeGreaterThan(0);
    fireEvent.click(within(queue).getByRole("checkbox", { name: "Select transfer T-7" }));
    fireEvent.click(within(screen.getByRole("region", { name: "Routed Orders" })).getByRole("checkbox", { name: "Select Sam Tech" }));
    fireEvent.click(screen.getByRole("button", { name: "Route" }));
    await waitFor(() => expect(api.addTransfers).toHaveBeenCalledWith("t1", "route1", ["tr1"]));
    expect(api.addStops).not.toHaveBeenCalled();
  });

  it("opens Routing Capacity", async () => {
    routing();
    api.fetchCapacity.mockResolvedValue([
      { resource_id: "r1", name: "Dana Driver", kind: "person", branch_id: "b1", working_minutes: 480, held_minutes: 120, free_minutes: 360, used_percent: 25, appointments: 4, capacity: 1 },
    ]);
    show(<RoutingTab />);
    fireEvent.click(screen.getByRole("button", { name: "View Capacity" }));
    const dialog = await screen.findByRole("dialog", { name: "Routing Capacity" });
    expect(await within(dialog).findByText("Dana Driver")).toBeTruthy();
    expect(within(dialog).getByText("Total Routing Capacity")).toBeTruthy();
    expect(within(dialog).getByText("25.00%")).toBeTruthy();
    expect(within(dialog).getAllByText("08:00").length).toBeGreaterThan(0);
    expect(within(dialog).getAllByText("06:00").length).toBeGreaterThan(0);
    fireEvent.click(within(dialog).getByRole("button", { name: "Warehouse" }));
    const table = await within(dialog).findByRole("table", { name: "Warehouse Routing Details" });
    expect(within(table).getByText("North Warehouse")).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Branch" }));
    const branches = await within(dialog).findByRole("table", { name: "Branch Routing Details" });
    expect(within(branches).getByText("Main Branch")).toBeTruthy();
  });
});

describe("Calendar > Map", { timeout: 60_000 }, () => {
  it("lists the technicians with their last position and route", async () => {
    ready();
    api.fetchRoutes.mockResolvedValue([
      {
        id: "route1",
        day: DAY,
        resource_id: "r1",
        resource_name: "Dana Driver",
        branch_id: "b1",
        status: "started",
        status_label: "Started",
        started_at: null,
        finished_at: null,
        optimized_at: null,
        source: "",
        feed_ref: "",
        drive_minutes: 42,
        stops: [{ id: "s1", route_id: "route1", position: 1, status: "planned", status_label: "Planned", drive_minutes: 12, appointment: appointment(), title: "Avery Patient", phone: "", order_number: "1001" }],
      },
    ]);
    api.fetchPositions.mockResolvedValue([{ resource_id: "r1", resource_name: "Dana Driver", route_id: "route1", latitude: 39.78, longitude: -89.65, accuracy_m: 10, reported_at: `${DAY}T15:00:00Z` }]);
    api.fetchResources.mockResolvedValue({ rows: [{ ...resource("r1", "Dana Driver"), vehicle_id: "v9" }, { ...resource("v9", "Truck 9"), kind: "vehicle" }], total: 2 });
    api.fetchMapPicture.mockRejectedValue(new ApiError(503, "service_unavailable", "the map provider is not set up"));
    show(<MapTab />);
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    const grid = await screen.findByRole("table", { name: "Technicians" }, { timeout: 10_000 });
    expect(await within(grid).findByText("39.78000, -89.65000")).toBeTruthy();
    expect(within(grid).getByText("Started")).toBeTruthy();
    expect(screen.getByRole("list", { name: "Dana Driver's route" })).toBeTruthy();
    expect(screen.getByRole("img", { name: "Technician positions" })).toBeTruthy();
    expect(within(grid).getAllByText("Truck 9").length).toBeGreaterThan(0);
    await waitFor(() => expect(api.fetchMapPicture).toHaveBeenCalledWith("t1", { west: -89.66, east: -89.64, south: 39.77, north: 39.79 }));
    expect(await screen.findByText(/map provider is not set up/i)).toBeTruthy();
  });
});

describe("Appointment page", { timeout: 60_000 }, () => {
  it("shows the appointment and its history, and confirms it", async () => {
    ready();
    api.fetchAppointment.mockResolvedValue(appointment());
    api.fetchAppointmentHistory.mockResolvedValue([{ at: `${DAY}T13:00:00Z`, from_status: null, to_status: "booked", origin: "person", by_user: "u1", by_module: "", reason: "" }]);
    api.moveAppointment.mockResolvedValue(appointment({ status: "confirmed" }));
    show(
      <Routes>
        <Route path="/classic/calendar/appointment/:appointmentId" element={<AppointmentDetailPage />} />
      </Routes>,
      "/classic/calendar/appointment/a1",
    );
    expect(await screen.findByText("Avery Patient", undefined, { timeout: 10_000 })).toBeTruthy();
    const history = await screen.findByRole("table", { name: "Appointment history" });
    expect(within(history).getByText("Booked")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(api.moveAppointment).toHaveBeenCalledWith("t1", "a1", "confirmed", ""));
  });
});

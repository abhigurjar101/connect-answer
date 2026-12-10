import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

const ops = vi.hoisted(() => ({
  getPreferencesApiV1MePreferencesGet: vi.fn(),
  savePreferencesApiV1MePreferencesPut: vi.fn(),
  saveOrganizationDefaultsApiV1MePreferencesOrganizationPut: vi.fn(),
  getDirectoryPlaceApiV1TenantsTenantIdDirectoryPlacesPlaceIdGet: vi.fn(),
}));
const data = vi.hoisted(() => ({
  fetchAccounts: vi.fn(),
  fetchAccount: vi.fn(),
  fetchActivities: vi.fn(),
  saveAccount: vi.fn(),
  moveAccount: vi.fn(),
  fetchTasks: vi.fn(),
  addTask: vi.fn(),
  fetchItems: vi.fn(),
  fetchOrders: vi.fn(),
  fetchDirectoryPeople: vi.fn(),
  fetchPlaces: vi.fn(),
  fetchPerson: vi.fn(),
  savePerson: vi.fn(),
  fetchPeople: vi.fn(),
  fetchPersonAccess: vi.fn(),
  fetchReports: vi.fn(),
  fetchReport: vi.fn(),
  runReport: vi.fn(),
  fetchDashboards: vi.fn(),
  fetchDashboardValues: vi.fn(),
  fetchMessages: vi.fn(),
  fetchOpportunities: vi.fn(),
  fetchBiReports: vi.fn(),
  fetchMyMailboxes: vi.fn(),
  fetchFolders: vi.fn(),
  fetchMail: vi.fn(),
  fetchMailMessage: vi.fn(),
}));

vi.mock("@connect/api-contracts", () => ops);
vi.mock("../../../app/session", () => ({
  useSession: () => ({
    session: {
      user: {
        id: "u1",
        email: "avery@example.test",
        full_name: "Avery Example",
      },
      tenants: [
        {
          id: "t1",
          name: "Example Medical",
          role: "owner",
          lifecycle_status: "active",
        },
      ],
    },
    signOut: vi.fn(),
  }),
}));
vi.mock("../../../features/crm/api", async (original) => ({
  ...(await original<typeof import("../../../features/crm/api")>()),
  fetchAccounts: data.fetchAccounts,
  fetchAccount: data.fetchAccount,
  fetchActivities: data.fetchActivities,
  saveAccount: data.saveAccount,
  moveAccount: data.moveAccount,
}));
vi.mock("../../../features/crm/opportunityApi", async (original) => ({
  ...(await original<typeof import("../../../features/crm/opportunityApi")>()),
  fetchOpportunities: data.fetchOpportunities,
}));
vi.mock("../../../features/mail/api", async (original) => ({
  ...(await original<typeof import("../../../features/mail/api")>()),
  fetchMyMailboxes: data.fetchMyMailboxes,
  fetchFolders: data.fetchFolders,
  fetchMail: data.fetchMail,
  fetchMailMessage: data.fetchMailMessage,
}));
vi.mock("../../../features/workqueue/api", async (original) => ({
  ...(await original<typeof import("../../../features/workqueue/api")>()),
  fetchTasks: data.fetchTasks,
  addTask: data.addTask,
  fetchItems: data.fetchItems,
}));
vi.mock("../../../features/orders/api", async (original) => ({
  ...(await original<typeof import("../../../features/orders/api")>()),
  fetchOrders: data.fetchOrders,
}));
vi.mock("../../../features/directory/api", async (original) => ({
  ...(await original<typeof import("../../../features/directory/api")>()),
  fetchPeople: data.fetchDirectoryPeople,
  fetchPlaces: data.fetchPlaces,
  fetchPerson: data.fetchPerson,
  savePerson: data.savePerson,
}));
vi.mock("../../../features/workspace/api", async (original) => ({
  ...(await original<typeof import("../../../features/workspace/api")>()),
  fetchPeople: data.fetchPeople,
  fetchPersonAccess: data.fetchPersonAccess,
}));
vi.mock("../../../features/reporting/api", async (original) => ({
  ...(await original<typeof import("../../../features/reporting/api")>()),
  fetchReports: data.fetchReports,
  fetchReport: data.fetchReport,
  runReport: data.runReport,
  fetchDashboards: data.fetchDashboards,
  fetchDashboardValues: data.fetchDashboardValues,
  fetchBiReports: data.fetchBiReports,
}));
vi.mock("../../../features/messaging/api", async (original) => ({
  ...(await original<typeof import("../../../features/messaging/api")>()),
  fetchMessages: data.fetchMessages,
}));

import { ApiError } from "../../../lib/api";
import { classicRoute } from "../../routes";

const LONG = { timeout: 10_000 };

vi.setConfig({ testTimeout: 30_000 });

const ACCOUNT = {
  id: "a1",
  directory_kind: "person",
  directory_id: "p1",
  name: "Dr. Rivera",
  directory_active: true,
  status: "active",
  status_reason: "",
  owner_user_id: "u1",
  territory: "North",
  tier: "a",
  quiet_since: null,
  created_at: "2026-11-01T10:00:00Z",
  updated_at: "2026-11-01T10:00:00Z",
  source: "person",
};
const PLACE_ACCOUNT = {
  ...ACCOUNT,
  id: "a2",
  directory_kind: "place",
  directory_id: "pl1",
  name: "Lakeside Clinic",
  tier: "b",
};
const PERSON = {
  id: "p1",
  first_name: "Ana",
  last_name: "Rivera",
  credential: "MD",
  npi: "1234567893",
  specialty: "Sleep",
  phone: "5550102000",
  fax: "",
  email: "ana@example.test",
  line1: "1 Main St",
  line2: "",
  city: "Springfield",
  state: "IL",
  zip: "62701",
  practice_name: "Rivera Sleep",
  notes: "",
  active: true,
  source: "person",
  label: "",
  created_at: "",
  created_by: null,
  updated_at: "",
  updated_by: null,
};
const PLACE = {
  ...PERSON,
  id: "pl1",
  name: "Lakeside Clinic",
  kind: "Clinic",
  phone: "5550103000",
  city: "Shelbyville",
  zip: "62565",
};
const TASK = {
  id: "k1",
  title: "Drop off brochures",
  record_type: "crm_account",
  record_id: "a1",
  status: "open",
  due_on: "2026-12-10",
  priority: "high",
  overdue: false,
  assigned_to: "u1",
  assigned_team_id: null,
  created_by: "u1",
  created_at: "2026-12-01T09:00:00Z",
  updated_at: "",
  done_at: null,
  done_by: null,
  source: "person",
};

function show(path: string) {
  const router = createMemoryRouter(
    [classicRoute(), { path: "/app/*", element: <p>New look home</p> }],
    { initialEntries: [path] },
  );
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

function ready() {
  ops.getPreferencesApiV1MePreferencesGet.mockResolvedValue({
    preferences: [
      {
        key: "ui",
        chosen: "classic",
        organization_default: null,
        effective: "classic",
      },
    ],
    can_set_defaults: true,
  });
  data.fetchPersonAccess.mockRejectedValue(
    new ApiError(403, "permission_denied", "no"),
  );
  data.fetchPeople.mockResolvedValue({
    members: [
      {
        user_id: "u1",
        full_name: "Avery Example",
        email: "avery@example.test",
      },
    ],
    invitations: [],
  });
  data.fetchAccounts.mockResolvedValue({
    rows: [ACCOUNT, PLACE_ACCOUNT],
    total: 2,
  });
  data.fetchAccount.mockResolvedValue(ACCOUNT);
  data.fetchActivities.mockResolvedValue({ rows: [], total: 5 });
  data.fetchTasks.mockResolvedValue({ rows: [TASK], total: 1 });
  data.fetchItems.mockResolvedValue({ rows: [], total: 0, counts: {} });
  data.fetchOrders.mockResolvedValue({ rows: [], total: 7 });
  data.fetchDirectoryPeople.mockResolvedValue({ rows: [PERSON], total: 1 });
  data.fetchPlaces.mockResolvedValue({ rows: [PLACE], total: 1 });
  data.fetchPerson.mockResolvedValue(PERSON);
  data.fetchOpportunities.mockResolvedValue({ rows: [], total: 3 });
}

beforeAll(async () => {
  await import("../../shell/ClassicLayout");
  await import("./crm/CrmDashboardPage");
  await import("./crm/AddPages");
  await import("./crm/ReferralSourceLists");
  await import("./crm/ReferralSourcePage");
  await import("./reports/ReportPages");
  await import("./mail/MailPage");
}, 60_000);

afterEach(() => {
  vi.clearAllMocks();
});

describe("classic CRM", () => {
  it("shows the CRM dashboard buckets, the title bar buttons and My Tasks", async () => {
    ready();
    show("/classic/crm/crmDashboard");
    expect(
      await screen.findByRole(
        "heading",
        { level: 1, name: "CRM Dashboard" },
        LONG,
      ),
    ).toBeTruthy();
    expect(
      await screen.findByLabelText("Referral Source: 2", undefined, LONG),
    ).toBeTruthy();
    expect(await screen.findByLabelText("Visit Maps: 5")).toBeTruthy();
    expect(await screen.findByLabelText("Opportunities: 3")).toBeTruthy();
    expect(await screen.findByText("Drop off brochures")).toBeTruthy();
    expect(await screen.findAllByText("Dr. Rivera")).toBeTruthy();
    expect(data.fetchTasks).toHaveBeenCalledWith(
      "t1",
      expect.objectContaining({
        view: "mine",
        status: "open",
        record_type: "crm_account",
      }),
    );
    expect(
      await screen.findByRole("link", { name: "All Task: 1" }),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Create" }));
    const menu = screen.getByRole("menu", { name: "Create" });
    expect(
      within(menu)
        .getByRole("menuitem", { name: "Add Task" })
        .getAttribute("href"),
    ).toBe("/classic/crm/crmDashboard/task/addTask");
    expect(
      within(menu).getByRole("menuitem", { name: "Add Facility" }),
    ).toBeTruthy();
  });

  it("adds a task on a referral source through the work queue", async () => {
    ready();
    data.addTask.mockResolvedValue({ ...TASK, id: "k2" });
    const router = show("/classic/crm/crmDashboard/task/addTask?account=a1");
    const form = await screen.findByRole("form", { name: "Add Task" }, LONG);
    await waitFor(() =>
      expect(
        (within(form).getByLabelText(/Doctor Name/) as HTMLSelectElement).value,
      ).toBe("a1"),
    );
    fireEvent.click(within(form).getByRole("button", { name: "Save" }));
    expect(await within(form).findByText("Task is required.")).toBeTruthy();
    fireEvent.change(within(form).getByLabelText(/^Task/), {
      target: { value: "Lunch and learn" },
    });
    fireEvent.change(within(form).getByLabelText("End Date"), {
      target: { value: "2026-12-15" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(data.addTask).toHaveBeenCalledWith("t1", {
        title: "Lunch and learn",
        record_type: "crm_account",
        record_id: "a1",
        due_on: "2026-12-15",
        priority: "normal",
        assigned_to: null,
      }),
    );
    await waitFor(() =>
      expect(router.state.location.pathname).toBe(
        "/classic/crm/crmDashboard/accounts/a1",
      ),
    );
  });

  it("searches referral sources by facility city", async () => {
    ready();
    show("/classic/crm/crmDashboard/referralSourceSearch");
    const form = await screen.findByRole(
      "form",
      { name: "Referral Source Search" },
      LONG,
    );
    fireEvent.click(
      within(form).getByRole("button", { name: /More Criteria/ }),
    );
    fireEvent.change(within(form).getByLabelText("Facility City"), {
      target: { value: "shelby" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Search" }));
    const grid = await screen.findByRole("table", {
      name: "Referral sources found",
    });
    expect(await within(grid).findByText("Lakeside Clinic")).toBeTruthy();
    expect(within(grid).queryByText("Dr. Rivera")).toBeNull();
  });

  it("saves a referral source's directory record and CRM fields", async () => {
    ready();
    data.savePerson.mockResolvedValue(PERSON);
    data.saveAccount.mockResolvedValue(ACCOUNT);
    show("/classic/crm/crmDashboard/accounts/a1");
    const form = await screen.findByRole(
      "form",
      { name: "Referral Source" },
      LONG,
    );
    expect(screen.getByLabelText("Referral source").textContent).toContain(
      "1234567893",
    );
    await waitFor(() =>
      expect(
        (within(form).getByLabelText(/First Name/) as HTMLInputElement).value,
      ).toBe("Ana"),
    );
    fireEvent.change(within(form).getByLabelText("Territory"), {
      target: { value: "South" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Update" }));
    await waitFor(() =>
      expect(data.saveAccount).toHaveBeenCalledWith("t1", "a1", {
        owner_user_id: "u1",
        territory: "South",
        tier: "a",
      }),
    );
    expect(data.savePerson).toHaveBeenCalledWith(
      "t1",
      "p1",
      expect.objectContaining({ first_name: "Ana", last_name: "Rivera" }),
    );
    expect(screen.getByRole("tab", { name: "Task" })).toBeTruthy();
  });
});

describe("classic reports", () => {
  const REPORT = {
    id: "orders.open",
    title: "Open orders",
    owner: "orders",
    description: "Orders still open",
    counter: false,
    params: [
      {
        name: "from",
        label: "Start Date",
        type: "date",
        required: true,
        choices: [],
      },
    ],
    columns: [
      { name: "number", label: "Order #", type: "text" },
      { name: "amount", label: "Amount", type: "money" },
    ],
  };

  it("lists the CA reports by group and runs one", async () => {
    ready();
    data.fetchReports.mockResolvedValue([REPORT]);
    data.fetchReport.mockResolvedValue(REPORT);
    data.runReport.mockResolvedValue({
      report_id: "orders.open",
      columns: REPORT.columns,
      rows: [{ number: "1001", amount: 12345 }],
      total: 1,
    });
    const router = show("/classic/report/ca/caDashboard");
    const tree = await screen.findByRole(
      "navigation",
      { name: "Reports" },
      LONG,
    );
    fireEvent.click(within(tree).getByRole("button", { name: "Order Report" }));
    fireEvent.click(within(tree).getByRole("button", { name: "Open orders" }));
    await waitFor(() =>
      expect(router.state.location.pathname).toBe(
        "/classic/report/ca/orders.open",
      ),
    );
    const form = await screen.findByRole("form", {
      name: "Open orders filter",
    });
    fireEvent.click(within(form).getByRole("button", { name: "Search" }));
    expect(
      await within(form).findByText("Start Date is required."),
    ).toBeTruthy();
    fireEvent.change(within(form).getByLabelText(/Start Date/), {
      target: { value: "2026-11-01" },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Search" }));
    expect(await screen.findByText("$123.45")).toBeTruthy();
    expect(data.runReport).toHaveBeenCalledWith(
      "t1",
      REPORT,
      expect.objectContaining({ params: { from: "2026-11-01" } }),
      0,
      500,
    );
  });

  it("shows a BI dashboard's counters", async () => {
    ready();
    data.fetchDashboards.mockResolvedValue({
      rows: [
        {
          id: "d1",
          name: "Daily",
          owner_user_id: "u1",
          shared: true,
          tiles: [],
          created_at: "",
          updated_at: "",
        },
      ],
      total: 1,
    });
    data.fetchDashboardValues.mockResolvedValue({
      dashboard: {},
      tiles: [
        {
          report_id: "orders.open",
          title: "Open orders",
          shown: true,
          buckets: [{ bucket: "all", value: 9 }],
          error: "",
        },
      ],
    });
    show("/classic/report/bi/biDashboard");
    const tree = await screen.findByRole(
      "navigation",
      { name: "Dashboards" },
      LONG,
    );
    fireEvent.click(
      within(tree).getByRole("button", { name: "Shared Dashboards" }),
    );
    fireEvent.click(within(tree).getByRole("button", { name: "Daily" }));
    expect(await screen.findByLabelText("Open orders: 9")).toBeTruthy();
  });
});

describe("classic Power BI", () => {
  it("says so when no Power BI account is set up", async () => {
    ready();
    data.fetchBiReports.mockResolvedValue({ set_up: false, reports: [] });
    show("/classic/report/powerBi/powerBiDashboard");
    expect(
      await screen.findByText(/Power BI is not set up. Staff connect/, undefined, LONG),
    ).toBeTruthy();
  });
});

describe("classic mail", () => {
  it("says so when Microsoft 365 is not connected", async () => {
    ready();
    data.fetchMyMailboxes.mockResolvedValue({ connected: false, mailboxes: [] });
    show("/classic/email");
    expect(
      await screen.findByText(/Mail is not set up yet/, undefined, LONG),
    ).toBeTruthy();
  });

  it("lists a mailbox's folders and mails, opens one and composes", async () => {
    ready();
    data.fetchMyMailboxes.mockResolvedValue({
      connected: true,
      mailboxes: [
        {
          id: "mb1",
          address: "intake@example.test",
          display_name: "Intake",
          kind: "shared",
          owner_user_id: null,
          member_ids: ["u1"],
          enabled: true,
          usable: true,
        },
      ],
    });
    data.fetchFolders.mockResolvedValue([
      { id: "f1", name: "Inbox", unread: 1, total: 1, parent_id: "", well_known: "inbox" },
      { id: "f2", name: "Sent Items", unread: 0, total: 1, parent_id: "", well_known: "sentitems" },
    ]);
    data.fetchMail.mockImplementation(
      async (_tenant: string, _box: string, search: { folder_id: string }) => ({
        messages:
          search.folder_id === "f1"
            ? [
                {
                  id: "m1",
                  subject: "Question about my order",
                  sender: { address: "pat@example.test", name: "" },
                  received_at: "2026-12-01T10:00:00Z",
                  preview: "Hello there",
                  read: false,
                  has_attachments: false,
                  flagged: false,
                },
              ]
            : [
                {
                  id: "m2",
                  subject: "Order shipped",
                  sender: { address: "intake@example.test", name: "Intake" },
                  received_at: "2026-12-02T10:00:00Z",
                  preview: "",
                  read: true,
                  has_attachments: false,
                  flagged: false,
                },
              ],
        next_token: "",
      }),
    );
    data.fetchMailMessage.mockResolvedValue({
      id: "m1",
      folder_id: "f1",
      subject: "Question about my order",
      sender: { address: "pat@example.test", name: "" },
      to: [{ address: "intake@example.test", name: "Intake" }],
      cc: [],
      bcc: [],
      received_at: "2026-12-01T10:00:00Z",
      body: "Hello there",
      read: true,
      attachments: [],
      conversation_id: "c1",
    });
    show("/classic/email");
    const list = await screen.findByRole("region", { name: "Mails" }, LONG);
    const first = await within(list).findByRole(
      "button",
      { name: /pat@example.test/ },
      LONG,
    );
    expect(within(list).queryByText("Order shipped")).toBeNull();
    fireEvent.click(first);
    const mail = await screen.findByRole("article", { name: "Mail" }, LONG);
    expect(within(mail).getByText("Question about my order")).toBeTruthy();
    expect(
      (within(mail).getByRole("button", { name: "Reply" }) as HTMLButtonElement)
        .disabled,
    ).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: /Sent Items/ }));
    expect(await within(list).findByText("Order shipped")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Compose Mail" }));
    expect(screen.getByRole("dialog", { name: "New Mail" })).toBeTruthy();
  });
});

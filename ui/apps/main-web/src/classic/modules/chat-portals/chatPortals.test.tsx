import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  fetchMessages: vi.fn(),
  sendText: vi.fn(),
  sendDocument: vi.fn(),
  resendMessage: vi.fn(),
  fetchTemplates: vi.fn(),
  fetchBroadcasts: vi.fn(),
  saveBroadcast: vi.fn(),
  approveBroadcast: vi.fn(),
  cancelBroadcast: vi.fn(),
  fetchContact: vi.fn(),
  fetchContacts: vi.fn(),
  saveContact: vi.fn(),
  addContact: vi.fn(),
  saveProfile: vi.fn(),
  fetchOrders: vi.fn(),
  fetchDocuments: vi.fn(),
  uploadDocument: vi.fn(),
  downloadDocument: vi.fn(),
  fetchNotes: vi.fn(),
  addNote: vi.fn(),
  fetchAppointments: vi.fn(),
  fetchPolicies: vi.fn(),
  fetchBranches: vi.fn(),
  fetchPeople: vi.fn(),
  lists: vi.fn(),
  fetchMarks: vi.fn(),
  saveMark: vi.fn(),
  sendNumberText: vi.fn(),
  fetchPatientChatCounts: vi.fn(),
  openPatientChat: vi.fn(),
  fetchPosts: vi.fn(),
  writePost: vi.fn(),
  markRead: vi.fn(),
  inviteGuest: vi.fn(),
  fetchChatPeople: vi.fn(),
  fetchChannels: vi.fn(),
  openDirect: vi.fn(),
  createChannel: vi.fn(),
  setMemberAdmin: vi.fn(),
  fetchBundles: vi.fn(),
  makeBundle: vi.fn(),
  downloadBundle: vi.fn(),
  fetchShares: vi.fn(),
  fetchAlerts: vi.fn(),
  addAlert: vi.fn(),
  changeAlert: vi.fn(),
  addClinical: vi.fn(),
}));

vi.mock("@connect/api-contracts", async (original) => ({
  ...(await original<typeof import("@connect/api-contracts")>()),
  getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet: api.lists,
}));
vi.mock("../../../app/WorkspaceContext", () => ({
  useWorkspace: () => ({ tenant: { id: "t1", name: "Example Medical", role: "owner" }, tenants: [], select: vi.fn(), canManage: true }),
}));
vi.mock("../../shell/access", () => ({
  useClassicAccess: () => ({ known: false, canManage: true, can: () => true, canWrite: () => true }),
}));
vi.mock("../../../features/messaging/api", async (original) => ({
  ...(await original<typeof import("../../../features/messaging/api")>()),
  fetchMessages: api.fetchMessages,
  sendText: api.sendText,
  sendDocument: api.sendDocument,
  resendMessage: api.resendMessage,
  fetchTemplates: api.fetchTemplates,
  fetchBroadcasts: api.fetchBroadcasts,
  saveBroadcast: api.saveBroadcast,
  approveBroadcast: api.approveBroadcast,
  cancelBroadcast: api.cancelBroadcast,
  fetchMarks: api.fetchMarks,
  saveMark: api.saveMark,
  sendNumberText: api.sendNumberText,
}));
vi.mock("../../../features/chat/api", async (original) => ({
  ...(await original<typeof import("../../../features/chat/api")>()),
  fetchPatientChatCounts: api.fetchPatientChatCounts,
  openPatientChat: api.openPatientChat,
  fetchPosts: api.fetchPosts,
  writePost: api.writePost,
  markRead: api.markRead,
  inviteGuest: api.inviteGuest,
  fetchChatPeople: api.fetchChatPeople,
  fetchChannels: api.fetchChannels,
  openDirect: api.openDirect,
  createChannel: api.createChannel,
  setMemberAdmin: api.setMemberAdmin,
}));
vi.mock("../../../features/documents/manage", async (original) => ({
  ...(await original<typeof import("../../../features/documents/manage")>()),
  fetchBundles: api.fetchBundles,
  makeBundle: api.makeBundle,
  downloadBundle: api.downloadBundle,
}));
vi.mock("../../../features/portal/proApi", async (original) => ({
  ...(await original<typeof import("../../../features/portal/proApi")>()),
  fetchShares: api.fetchShares,
}));
vi.mock("../../../features/contacts/recordApi", async (original) => ({
  ...(await original<typeof import("../../../features/contacts/recordApi")>()),
  fetchAlerts: api.fetchAlerts,
  addAlert: api.addAlert,
  changeAlert: api.changeAlert,
  addClinical: api.addClinical,
}));
vi.mock("../../../features/contacts/api", async (original) => ({
  ...(await original<typeof import("../../../features/contacts/api")>()),
  fetchContact: api.fetchContact,
  fetchContacts: api.fetchContacts,
  saveContact: api.saveContact,
  addContact: api.addContact,
  saveProfile: api.saveProfile,
}));
vi.mock("../../../features/orders/api", async (original) => ({
  ...(await original<typeof import("../../../features/orders/api")>()),
  fetchOrders: api.fetchOrders,
}));
vi.mock("../../../features/documents/api", async (original) => ({
  ...(await original<typeof import("../../../features/documents/api")>()),
  fetchDocuments: api.fetchDocuments,
  uploadDocument: api.uploadDocument,
  downloadDocument: api.downloadDocument,
}));
vi.mock("../../../features/workqueue/api", async (original) => ({
  ...(await original<typeof import("../../../features/workqueue/api")>()),
  fetchNotes: api.fetchNotes,
  addNote: api.addNote,
}));
vi.mock("../../../features/scheduling/api", async (original) => ({
  ...(await original<typeof import("../../../features/scheduling/api")>()),
  fetchAppointments: api.fetchAppointments,
}));
vi.mock("../../../features/coverage/api", async (original) => ({
  ...(await original<typeof import("../../../features/coverage/api")>()),
  fetchPolicies: api.fetchPolicies,
}));
vi.mock("../../../features/workspace/api", async (original) => ({
  ...(await original<typeof import("../../../features/workspace/api")>()),
  fetchBranches: api.fetchBranches,
  fetchPeople: api.fetchPeople,
}));

import { ClassicToastProvider, ConfirmProvider } from "../../components";
import { BroadcastHistoryPage } from "./BroadcastHistoryPage";
import { CareNavigatorPage } from "./CareNavigatorPage";
import { ConnectUsPage } from "./ConnectUsPage";
import { conversationsOf, notResponded } from "./conversations";
import { FacilityBucketPage, FacilityDownloadsPage, FacilityPortalPage } from "./FacilityPortalPages";
import { PatientDashboardPage } from "./PatientDashboardPage";
import { ProductTourPage } from "./ProductTourPage";

const contact = (id: string, first: string, last: string, extra: Record<string, unknown> = {}) => ({
  id,
  first_name: first,
  last_name: last,
  middle_name: "",
  title: "",
  suffix: "",
  dob: "1980-02-03",
  gender: "female",
  marital_status: "",
  language: "",
  contact_methods: ["text"],
  phone: "",
  mobile: "5551234567",
  work_phone: "",
  email: "pat@example.test",
  address: "",
  address2: "",
  city: "Springfield",
  state: "IL",
  zip: "62701",
  county: "",
  time_zone: "",
  addresses: [],
  status: "active",
  do_not_contact: false,
  active: true,
  source: "person",
  label: "",
  created_at: "",
  created_by: null,
  updated_at: "",
  updated_by: null,
  ...extra,
});

const message = (id: string, extra: Record<string, unknown>) => ({
  id,
  direction: "out",
  channel: "text",
  status: "delivered",
  record_type: "",
  record_id: null,
  contact_id: null,
  address: "+15551234567",
  audience: "patient",
  purpose: "care",
  module: "messaging",
  employee: "",
  template_key: "",
  template_version: 0,
  created_at: "2026-12-01T10:00:00Z",
  not_before: null,
  sent_at: null,
  provider_ref: "",
  attempt: 1,
  final: true,
  sent_by: null,
  problem: "",
  body: "",
  source: "person",
  ...extra,
});

const order = (id: string, extra: Record<string, unknown> = {}) => ({
  id,
  contact_id: "c1",
  number: `10${id}`,
  status: "open",
  order_type: "cpap",
  branch_id: null,
  order_date: "2026-12-01",
  needed_date: "2026-12-10",
  self_pay: false,
  prescriber_name: "Dr. Example",
  prescriber_npi: "1234567890",
  external_id: "",
  items: [],
  created_at: "2026-12-01T10:00:00Z",
  updated_at: "",
  status_changed_at: null,
  created_by: null,
  updated_by: null,
  source: "person",
  assignee_id: null,
  purpose: "delivery",
  from_order_id: null,
  made_from: "",
  approval: "",
  approval_by: null,
  approval_at: null,
  approval_note: "",
  ...extra,
});

const MESSAGES = [
  message("m1", { contact_id: "c1", direction: "in", body: "Is my order ready?", created_at: "2026-12-01T09:00:00Z" }),
  message("m2", { contact_id: "c1", direction: "out", body: "Yes, tomorrow.", created_at: "2026-12-01T09:05:00Z" }),
  message("m3", { contact_id: null, direction: "in", address: "+15559876543", body: "Who is this?", created_at: "2026-12-01T11:00:00Z" }),
];

function ready() {
  api.fetchMessages.mockImplementation(async (_tenant: string, search: { contact_id?: string; record_type?: string }) => {
    if (search.record_type) return { rows: [message("b1", { contact_id: "c1", status: "sent", sent_at: "2026-12-02T10:00:00Z" })], total: 1 };
    const rows = search.contact_id ? MESSAGES.filter((row) => row.contact_id === search.contact_id) : MESSAGES;
    return { rows, total: rows.length };
  });
  api.fetchContact.mockImplementation(async (_tenant: string, id: string) => contact(id, id === "c1" ? "Pat" : "Lee", "Example"));
  api.fetchContacts.mockResolvedValue({ rows: [], total: 0 });
  api.fetchTemplates.mockResolvedValue([]);
  api.fetchOrders.mockResolvedValue({ rows: [order("1")], total: 1 });
  api.fetchDocuments.mockResolvedValue({
    rows: [
      {
        id: "d1",
        kind: "OT",
        title: "Prescription.pdf",
        owner_type: "order",
        owner_id: "1",
        content_type: "application/pdf",
        size_bytes: 2048,
        page_count: 1,
        sha256: "",
        version: 1,
        received_at: "2026-12-01T10:00:00Z",
        updated_at: "",
        created_by: null,
        active: true,
        source: "person",
      },
    ],
    total: 1,
  });
  api.fetchNotes.mockResolvedValue({ rows: [], total: 0 });
  api.fetchAppointments.mockResolvedValue({ rows: [], total: 0 });
  api.fetchPolicies.mockResolvedValue({ rows: [{ id: "p1", level: "primary", in_force: true, payer_name: "Example Health" }], total: 1 });
  api.fetchBranches.mockResolvedValue([]);
  api.fetchPeople.mockResolvedValue({ members: [], invitations: [] });
  api.lists.mockResolvedValue({ lists: [] });
  api.fetchMarks.mockResolvedValue([]);
  api.saveMark.mockResolvedValue({});
  api.fetchPatientChatCounts.mockResolvedValue([{ contact_id: "c1", team: 2, external: 0 }]);
  api.fetchChatPeople.mockResolvedValue({ people: [{ user_id: "u2", name: "Robin Staff" }] });
  api.fetchChannels.mockResolvedValue({ channels: [], browse: [] });
  api.fetchShares.mockResolvedValue({ shares: [], total: 0 });
  api.fetchAlerts.mockResolvedValue([]);
  api.fetchBundles.mockResolvedValue([]);
  api.markRead.mockResolvedValue(undefined);
}

const channel = (id: string, extra: Record<string, unknown> = {}) => ({
  id,
  kind: "channel",
  name: id,
  title: id,
  topic: "",
  private: true,
  archived: false,
  created_at: "",
  unread: 0,
  last_post_at: null,
  member: true,
  admin: true,
  favourite: false,
  email_notice: false,
  ...extra,
});

function show(element: ReactNode, path = "/", route = "*") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ClassicToastProvider>
        <ConfirmProvider>
          <MemoryRouter initialEntries={[path]}>
            <Routes>
              <Route path={route} element={element} />
            </Routes>
          </MemoryRouter>
        </ConfirmProvider>
      </ClassicToastProvider>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
});

describe("the conversation list", () => {
  it("groups texts by patient, else by number, newest first", () => {
    const found = conversationsOf(MESSAGES as never);
    expect(found.map((conversation) => conversation.key)).toEqual(["n:+15559876543", "c:c1"]);
    expect(found[1]?.count).toBe(2);
    expect(found[1]?.waiting).toBe(0);
    expect(found[0]?.waiting).toBe(1);
    expect(notResponded(found, "oldest").map((conversation) => conversation.key)).toEqual(["n:+15559876543"]);
  });
});

describe("Patient Dashboard", () => {
  it("lists the conversations, opens one and sends a text", async () => {
    ready();
    api.sendText.mockResolvedValue(message("m9", {}));
    show(<PatientDashboardPage />);
    const list = await screen.findByRole("complementary", { name: "Chat list" });
    const row = await within(list).findByText("Pat Example");
    expect(within(list).queryByText("Who is this?")).toBeNull();
    fireEvent.click(row);
    expect(await screen.findByText("Is my order ready?")).toBeTruthy();
    expect(await screen.findByText("Example Health")).toBeTruthy();
    fireEvent.change(screen.getByRole("textbox", { name: "Enter Text" }), { target: { value: "See you tomorrow" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(api.sendText).toHaveBeenCalledWith("t1", "c1", "See you tomorrow", "care"));
  });

  it("shows the unregistered numbers when switched", async () => {
    ready();
    show(<PatientDashboardPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Show unregistered patients" }));
    expect(await screen.findByText("(555) 987-6543")).toBeTruthy();
  });

  it("saves DND from the patient panel and adds a note", async () => {
    ready();
    api.saveContact.mockImplementation(async (_tenant: string, id: string, input: Record<string, unknown>) => contact(id, "Pat", "Example", input));
    api.addNote.mockResolvedValue({ id: "n1" });
    show(<PatientDashboardPage />, "/?contact=c1");
    const dnd = await screen.findByRole("checkbox", { name: "Activate DND" });
    fireEvent.click(dnd);
    await waitFor(() => expect(api.saveContact).toHaveBeenCalledWith("t1", "c1", expect.objectContaining({ do_not_contact: true, first_name: "Pat" })));

    fireEvent.click(screen.getByRole("tab", { name: /Notes/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Add Note" }));
    fireEvent.change(screen.getByRole("textbox", { name: /Note/ }), { target: { value: "Prefers mornings" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(api.addNote).toHaveBeenCalledWith("t1", { record_type: "contact", record_id: "c1", text: "Prefers mornings", pinned: false, kind: "", severity: "", assigned_to: null }),
    );
  });

  it("marks a conversation unread and shows the team chat counts", async () => {
    ready();
    show(<PatientDashboardPage />);
    const list = await screen.findByRole("complementary", { name: "Chat list" });
    await within(list).findByText("Pat Example");
    await waitFor(() => expect(within(list).getByTitle("My Team (unread)").textContent).toContain("2"));
    fireEvent.click(within(list).getByRole("button", { name: "Actions for Pat Example" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Mark as Unread" }));
    await waitFor(() => expect(api.saveMark).toHaveBeenCalledWith("t1", { contact_id: "c1", number: "" }, { unread: true }));
    fireEvent.click(within(list).getByRole("checkbox", { name: "Show Archived" }));
    expect(await within(list).findByText("No data found to display.")).toBeTruthy();
  });

  it("writes in the patient's team conversation", async () => {
    ready();
    api.openPatientChat.mockResolvedValue(channel("pt-team"));
    api.fetchPosts.mockResolvedValue({
      posts: [{ id: "p1", channel_id: "pt-team", author: "u2", author_name: "Robin Staff", author_kind: "staff", mine: false, body: "Card is in.", mentions: [], everyone: false, created_at: "2026-12-01T10:00:00Z", edited_at: null, deleted: false }],
      more: false,
    });
    api.writePost.mockResolvedValue({});
    show(<PatientDashboardPage />, "/?contact=c1");
    fireEvent.click(await screen.findByRole("tab", { name: /My Team/ }));
    expect(await screen.findByText("Card is in.")).toBeTruthy();
    expect(api.openPatientChat).toHaveBeenCalledWith("t1", "c1", "team");
    await waitFor(() => expect(api.markRead).toHaveBeenCalledWith("t1", "pt-team"));
    fireEvent.change(screen.getByRole("textbox", { name: "Message My Team" }), { target: { value: "Thanks" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(api.writePost).toHaveBeenCalledWith("t1", "pt-team", { body: "Thanks", mentions: [], everyone: false }));
  });

  it("answers a number with no patient", async () => {
    ready();
    api.sendNumberText.mockResolvedValue(message("m9", {}));
    show(<PatientDashboardPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Show unregistered patients" }));
    fireEvent.click(await screen.findByText("(555) 987-6543"));
    fireEvent.change(await screen.findByRole("textbox", { name: "Enter Text" }), { target: { value: "This is the clinic." } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(api.sendNumberText).toHaveBeenCalledWith("t1", "+15559876543", "This is the clinic."));
  });

  it("fills the composer from a text template", async () => {
    ready();
    api.fetchTemplates.mockResolvedValue([{ owner: "orders", key: "ready", channel: "text", label: "Order ready", body: "Your order is ready." }]);
    show(<PatientDashboardPage />, "/?contact=c1");
    fireEvent.click(await screen.findByRole("button", { name: "Chat actions" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Text Template" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByRole("combobox", { name: /Template/ }), { target: { value: "orders/ready" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Use Template" }));
    expect((screen.getByRole("textbox", { name: "Enter Text" }) as HTMLTextAreaElement).value).toBe("Your order is ready.");
  });

  it("writes a broadcast for the patients found", async () => {
    ready();
    api.saveBroadcast.mockResolvedValue({ id: "b1" });
    show(<PatientDashboardPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Chat Broadcast" }));
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    fireEvent.click(await screen.findByRole("checkbox", { name: "Select Pat Example" }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.change(screen.getByRole("textbox", { name: /Text Message/ }), { target: { value: "Our office is closed Friday. Reply STOP to opt out." } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() =>
      expect(api.saveBroadcast).toHaveBeenCalledWith("t1", expect.objectContaining({ body: "Our office is closed Friday. Reply STOP to opt out.", contact_ids: ["c1"], purpose: "care" })),
    );
    expect(await screen.findByText("Summary")).toBeTruthy();
  });
});

describe("Chat Broadcast History", () => {
  it("lists the batches, approves one and opens its texts", async () => {
    ready();
    api.fetchBroadcasts.mockResolvedValue({
      rows: [
        {
          id: "b1aaaaaa-0000",
          name: "Holiday hours",
          body: "Closed Friday. Reply STOP to opt out.",
          purpose: "care",
          contact_ids: ["c1"],
          status: "draft",
          created_at: "2026-12-01T10:00:00Z",
          created_by: "u1",
          updated_at: "",
          updated_by: null,
          approved_at: null,
          approved_by: null,
          cancelled_at: null,
          cancelled_by: null,
          cancel_reason: "",
          counts: { sent: 0 },
        },
      ],
      total: 1,
    });
    api.approveBroadcast.mockResolvedValue({});
    show(<BroadcastHistoryPage />);
    expect(await screen.findByText("Holiday hours")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Approve Holiday hours" }));
    await waitFor(() => expect(api.approveBroadcast).toHaveBeenCalledWith("t1", "b1aaaaaa-0000"));
    fireEvent.click(screen.getByRole("button", { name: "View Holiday hours" }));
    expect(await screen.findByText("Broadcast History")).toBeTruthy();
    await waitFor(() => expect(api.fetchMessages).toHaveBeenCalledWith("t1", { record_type: "messaging_broadcast", record_id: "b1aaaaaa-0000", limit: 200 }));
  });
});

describe("Connect Us", () => {
  it("lists the registered patients and adds a team with its people", async () => {
    ready();
    api.createChannel.mockResolvedValue(channel("ch1", { private: false }));
    api.setMemberAdmin.mockResolvedValue(undefined);
    show(<ConnectUsPage />);
    expect(await screen.findByText("Pat Example")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add Team" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByRole("textbox", { name: /Group Name/ }), { target: { value: "Intake" } });
    fireEvent.click(await within(dialog).findByRole("checkbox", { name: "Robin Staff" }));
    fireEvent.click(within(dialog).getByRole("checkbox", { name: "Admin" }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.createChannel).toHaveBeenCalledWith("t1", { name: "Intake", topic: "", private: false, members: ["u2"] }));
    await waitFor(() => expect(api.setMemberAdmin).toHaveBeenCalledWith("t1", "ch1", "u2", true));
  });

  it("starts a direct chat with a user and lists the conversation groups", async () => {
    ready();
    api.fetchChannels.mockResolvedValue({ channels: [channel("Night shift")], browse: [] });
    api.openDirect.mockResolvedValue(channel("dm1", { kind: "direct" }));
    show(<ConnectUsPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Conversation Groups" }));
    expect(await screen.findByText("Night shift")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Users" }));
    fireEvent.click(await screen.findByText("Robin Staff"));
    await waitFor(() => expect(api.openDirect).toHaveBeenCalledWith("t1", ["u2"]));
  });

  it("texts back a number from Ad-Hoc Text", async () => {
    ready();
    api.sendNumberText.mockResolvedValue(message("m9", {}));
    show(<ConnectUsPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Ad-Hoc Text" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByRole("textbox", { name: /Mobile No/ }), { target: { value: "(555) 987-6543" } });
    fireEvent.change(within(dialog).getByRole("textbox", { name: /Message/ }), { target: { value: "Hello" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Start Conversation" }));
    await waitFor(() => expect(api.sendNumberText).toHaveBeenCalledWith("t1", "5559876543", "Hello"));
  });
});

describe("Facility Portal", () => {
  it("shows the buckets and the recent open orders with their documents", async () => {
    ready();
    show(<FacilityPortalPage />);
    expect(await screen.findByText("Open Orders")).toBeTruthy();
    expect(await screen.findByText("101")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Documents of order 101" }));
    const picked = await screen.findByRole("checkbox", { name: "Select Prescription.pdf" });
    fireEvent.click(picked);
    expect(await screen.findByText(/Selected 1 document\(s\) to download/)).toBeTruthy();
  });

  it("searches a bucket's orders", async () => {
    ready();
    show(<FacilityBucketPage />, "/classic/labPortal/labPortalBucketList/on_hold", "/classic/labPortal/labPortalBucketList/:code");
    fireEvent.click(await screen.findByRole("button", { name: "Search" }));
    await waitFor(() => expect(api.fetchOrders).toHaveBeenCalledWith("t1", expect.objectContaining({ status: "on_hold" })));
  });

  it("searches a bucket by doctor and setup date", async () => {
    ready();
    show(<FacilityBucketPage />, "/classic/labPortal/labPortalBucketList/open", "/classic/labPortal/labPortalBucketList/:code");
    fireEvent.change(await screen.findByRole("textbox", { name: /Doctor/ }), { target: { value: "Example" } });
    fireEvent.change(screen.getByRole("combobox", { name: /Setup Date/ }), { target: { value: "past" } });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    await waitFor(() => expect(api.fetchOrders).toHaveBeenCalledWith("t1", expect.objectContaining({ prescriber: "Example", needed_to: expect.any(String) })));
  });

  it("zips the picked documents under the name given", async () => {
    ready();
    api.fetchDocuments.mockResolvedValue({
      rows: ["d1", "d2"].map((id) => ({ id, kind: "OT", title: `${id}.pdf`, owner_type: "order", owner_id: "1", size_bytes: 10, received_at: "2026-12-01T10:00:00Z" })),
      total: 2,
    });
    api.makeBundle.mockResolvedValue({ id: "z1" });
    api.downloadBundle.mockResolvedValue({ data: "", content_type: "application/zip", file_name: "x.zip" });
    show(<FacilityPortalPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Documents of order 101" }));
    fireEvent.click(await screen.findByRole("checkbox", { name: "Select d1.pdf" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Select d2.pdf" }));
    // The rows have their own Download buttons; the picked files' one comes last.
    const downloads = screen.getAllByRole("button", { name: "Download" });
    fireEvent.click(downloads[downloads.length - 1] as HTMLElement);
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByRole("textbox", { name: /Zip File Name/ }), { target: { value: "december" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Download" }));
    await waitFor(() => expect(api.makeBundle).toHaveBeenCalledWith("t1", ["d1", "d2"], "december"));
  });

  it("lists the zipped downloads", async () => {
    api.fetchBundles.mockResolvedValue([
      { id: "z1", name: "december", file_count: 3, size_bytes: 4096, created_at: "2026-12-01T10:00:00Z", expires_at: "2099-01-01T00:00:00Z" },
    ]);
    show(<FacilityDownloadsPage />);
    expect(await screen.findByText("december")).toBeTruthy();
    expect(screen.getByText("Ready")).toBeTruthy();
  });
});

describe("Care Navigator", () => {
  it("registers a new patient and uploads their documents", async () => {
    ready();
    api.addContact.mockResolvedValue({ contact: contact("c7", "Sam", "Example"), duplicates: [] });
    api.saveProfile.mockResolvedValue({});
    api.uploadDocument.mockResolvedValue({ id: "d7" });
    show(<CareNavigatorPage />);
    fireEvent.click(await screen.findByRole("button", { name: "clicking here" }));
    fireEvent.change(screen.getByLabelText(/First Name/), { target: { value: "Sam" } });
    fireEvent.change(screen.getByLabelText(/Last Name/), { target: { value: "Example" } });
    fireEvent.change(screen.getByLabelText(/Date of Birth/), { target: { value: "1990-05-06" } });
    fireEvent.change(screen.getByLabelText(/Weight/), { target: { value: "180" } });
    fireEvent.change(screen.getByLabelText(/Employer/), { target: { value: "Acme Works" } });
    fireEvent.click(screen.getByRole("radio", { name: /Co-Pay/ }));
    fireEvent.change(screen.getByLabelText(/Allergy/), { target: { value: "Latex" } });
    api.addNote.mockResolvedValue({ id: "n1" });
    api.addClinical.mockResolvedValue({ id: "a1" });
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => expect(api.addContact).toHaveBeenCalledWith("t1", expect.objectContaining({ first_name: "Sam", last_name: "Example", dob: "1990-05-06" })));
    await waitFor(() => expect(api.saveProfile).toHaveBeenCalledWith("t1", "c7", { height_ft: null, height_in: null, weight_lbs: 180 }));
    await waitFor(() => expect(api.addNote).toHaveBeenCalledWith("t1", { record_type: "contact", record_id: "c7", text: "Employer: Acme Works\nPayment Information: Co-Pay" }));
    await waitFor(() => expect(api.addClinical).toHaveBeenCalledWith("t1", "c7", expect.objectContaining({ kind: "allergy", name: "Latex" })));
    fireEvent.click(await screen.findByRole("button", { name: "Complete" }));
    expect(await screen.findByText(/Sam Example is registered/)).toBeTruthy();
  });
});

describe("Product Tour", () => {
  it("filters the tours and shows the chosen one's steps", async () => {
    show(<ProductTourPage />);
    expect(screen.getByText("Please select a product tour from the list to view its steps.")).toBeTruthy();
    fireEvent.change(screen.getByRole("textbox", { name: "Search" }), { target: { value: "broadcast" } });
    fireEvent.click(await screen.findByRole("button", { name: "Send a broadcast" }));
    expect(screen.getByText("Have it approved")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Register a patient" })).toBeNull();
  });
});

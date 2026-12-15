import { fireEvent, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const data = vi.hoisted(() => ({
  fetchContacts: vi.fn(),
  fetchOrders: vi.fn(),
  fetchContact: vi.fn(),
  fetchItems: vi.fn(),
  markSeen: vi.fn(),
}));

vi.mock("../../../app/session", () => ({
  useSession: () => ({
    session: {
      user: { id: "u1", email: "avery@example.test", full_name: "Avery Example" },
      tenants: [{ id: "t1", name: "Example Medical", role: "member", lifecycle_status: "active" }],
    },
    signOut: vi.fn(),
  }),
}));
vi.mock("../../../features/contacts/api", async (original) => ({
  ...(await original<typeof import("../../../features/contacts/api")>()),
  fetchContacts: data.fetchContacts,
  fetchContact: data.fetchContact,
}));
vi.mock("../../../features/orders/api", async (original) => ({
  ...(await original<typeof import("../../../features/orders/api")>()),
  fetchOrders: data.fetchOrders,
}));
vi.mock("../../../features/workqueue/api", async (original) => ({
  ...(await original<typeof import("../../../features/workqueue/api")>()),
  fetchItems: data.fetchItems,
  markSeen: data.markSeen,
}));
vi.mock("../../../features/workspace/api", () => ({
  fetchPeople: vi.fn().mockResolvedValue({ members: [], invitations: [] }),
  fetchBranches: vi.fn().mockResolvedValue([]),
  fetchPersonAccess: vi.fn().mockRejectedValue(new Error("not allowed")),
}));
vi.mock("../../../features/intake/api", () => ({ fetchLists: vi.fn().mockResolvedValue({ groups: [], lists: [] }) }));

import { HeaderOverrideProvider, TitleBar, useHeaderOverride } from "../../shell/PageHeader";
import { BucketsPage } from "./buckets/BucketsPage";
import { PatientSearchPage } from "./patients/PatientSearchPage";
import { stubAccess } from "./shared/accessStub";
import { showClassic } from "./shared/testing";

/** The shell's title bar, where a page's "Add Patient" button is drawn. */
function WithTitleBar({ children }: { children: ReactNode }) {
  const [override, setOverride] = useHeaderOverride();
  return (
    <HeaderOverrideProvider onChange={setOverride}>
      <TitleBar title="Page" actions={override?.actions} />
      {children}
    </HeaderOverrideProvider>
  );
}

const order = {
  id: "o1",
  contact_id: "c1",
  number: "1001",
  status: "on_hold",
  order_type: "CP",
  branch_id: null,
  order_date: "2026-11-30",
  needed_date: "2026-12-10",
  self_pay: false,
  prescriber_name: "Dr. Example",
  prescriber_npi: "1234567890",
  external_id: "",
  items: [],
  created_at: "2026-11-30T15:00:00Z",
  updated_at: "2026-11-30T15:00:00Z",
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
};
const contact = { id: "c1", first_name: "Pat", last_name: "Exampleson", middle_name: "", dob: "1950-01-02", phone: "5550100142", mobile: "", work_phone: "", email: "", city: "", state: "", zip: "", label: "" };

beforeEach(() => {
  data.fetchContacts.mockResolvedValue({ rows: [], total: 0 });
  data.fetchOrders.mockResolvedValue({ rows: [order], total: 1 });
  data.fetchContact.mockResolvedValue(contact);
  data.fetchItems.mockResolvedValue({ rows: [], total: 0 });
});
afterEach(() => {
  vi.clearAllMocks();
  vi.unstubAllGlobals();
});

describe("patient index follows the person's access (D49 section 6, criterion 12)", () => {
  it("with contacts.see at write and contacts.change at write: search form and Add Patient", async () => {
    stubAccess({ "contacts.see": "write", "contacts.change": "write" });
    showClassic(<WithTitleBar><PatientSearchPage /></WithTitleBar>);
    expect(await screen.findByText(/Add Patient/)).toBeTruthy();
    expect(screen.getByLabelText("Last Name")).toBeTruthy();
  });

  it("without contacts.change at write there is no Add Patient button (read is not enough)", async () => {
    const asked = stubAccess({ "contacts.see": "write", "contacts.change": "read" });
    showClassic(<WithTitleBar><PatientSearchPage /></WithTitleBar>);
    expect(await screen.findByLabelText("Last Name")).toBeTruthy();
    await waitFor(() => expect(asked).toHaveBeenCalled());
    // The snapshot has arrived; the button is gone, and stays gone.
    await waitFor(() => expect(screen.queryByText(/Add Patient/)).toBeNull());
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.queryByText(/Add Patient/)).toBeNull();
  });

  it("without contacts.see the page names the missing permission instead of the search form", async () => {
    stubAccess({ "orders.see": "write" });
    showClassic(<WithTitleBar><PatientSearchPage /></WithTitleBar>);
    expect(await screen.findByText(/contacts\.see/)).toBeTruthy();
    expect(screen.getByText(/You do not have access to/)).toBeTruthy();
    expect(screen.queryByLabelText("Last Name")).toBeNull();
    expect(screen.queryByText(/Add Patient/)).toBeNull();
    expect(data.fetchContacts).not.toHaveBeenCalled();
  });
});

describe("order index follows the person's access (D49 section 6, criterion 12)", () => {
  it("with orders.see and orders.change at write: the grid and the bulk change control", async () => {
    stubAccess({ "orders.see": "write", "orders.change": "write", "contacts.see": "read" });
    showClassic(<BucketsPage />, { at: "/b?status=on_hold" });
    expect(await screen.findByText("1001")).toBeTruthy();
    fireEvent.click(await screen.findByLabelText("Select order 1001"));
    expect(await screen.findByRole("button", { name: "Bulk Action" })).toBeTruthy();
  });

  it("without orders.change at write there are no change actions", async () => {
    const asked = stubAccess({ "orders.see": "write", "orders.change": "read", "contacts.see": "read" });
    showClassic(<BucketsPage />, { at: "/b?status=on_hold" });
    expect(await screen.findByText("1001")).toBeTruthy();
    await waitFor(() => expect(asked).toHaveBeenCalled());
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.queryByLabelText("Select order 1001")).toBeNull();
    expect(screen.queryByRole("button", { name: "Bulk Action" })).toBeNull();
  });

  it("without orders.see the page names the missing permission instead of the grid", async () => {
    stubAccess({ "contacts.see": "write" });
    showClassic(<BucketsPage />, { at: "/b?status=on_hold" });
    expect(await screen.findByText(/orders\.see/)).toBeTruthy();
    expect(screen.getByText(/You do not have access to/)).toBeTruthy();
    expect(screen.queryByText("1001")).toBeNull();
    await waitFor(() => expect(screen.queryByRole("button", { name: "Bulk Action" })).toBeNull());
  });
});

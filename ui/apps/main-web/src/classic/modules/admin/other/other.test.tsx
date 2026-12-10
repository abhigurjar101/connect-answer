import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const data = vi.hoisted(() => ({
  fetchPersonAccess: vi.fn(),
  fetchPortalSettings: vi.fn(),
  savePortalSettings: vi.fn(),
  fetchSettings: vi.fn(),
  saveSettings: vi.fn(),
  fetchInbound: vi.fn(),
  forgotPassword: vi.fn(),
  fetchMfa: vi.fn(),
  fetchPasskeys: vi.fn(),
  auditApiV1AdminAuditGet: vi.fn(),
  fetchRecords: vi.fn(),
  addRecord: vi.fn(),
  fetchMyRecords: vi.fn(),
  addMyRecord: vi.fn(),
  saveMyRecord: vi.fn(),
  fetchBiReports: vi.fn(),
}));
vi.mock("../../../../features/reference/records", async (original) => ({
  ...(await original<typeof import("../../../../features/reference/records")>()),
  fetchRecords: data.fetchRecords,
  addRecord: data.addRecord,
  fetchMyRecords: data.fetchMyRecords,
  addMyRecord: data.addMyRecord,
  saveMyRecord: data.saveMyRecord,
}));
vi.mock("../../../../features/reporting/api", async (original) => ({
  ...(await original<typeof import("../../../../features/reporting/api")>()),
  fetchBiReports: data.fetchBiReports,
}));
vi.mock("@connect/api-contracts", async (original) => ({
  ...(await original<object>()),
  auditApiV1AdminAuditGet: data.auditApiV1AdminAuditGet,
}));
vi.mock("../../../../app/session", () => ({
  useSession: () => ({
    session: {
      user: { id: "u1", email: "avery@example.test", full_name: "Avery Example" },
      tenants: [{ id: "t1", name: "Example Medical", role: "owner", lifecycle_status: "active" }],
    },
    signOut: vi.fn(),
  }),
}));
vi.mock("../../../../features/workspace/api", async (original) => ({
  ...(await original<typeof import("../../../../features/workspace/api")>()),
  fetchPersonAccess: data.fetchPersonAccess,
  fetchMfa: data.fetchMfa,
  fetchPasskeys: data.fetchPasskeys,
}));
vi.mock("../../../../features/portal/api", async (original) => ({
  ...(await original<typeof import("../../../../features/portal/api")>()),
  fetchPortalSettings: data.fetchPortalSettings,
  savePortalSettings: data.savePortalSettings,
}));
vi.mock("../../../../features/messaging/api", async (original) => ({
  ...(await original<typeof import("../../../../features/messaging/api")>()),
  fetchSettings: data.fetchSettings,
  saveSettings: data.saveSettings,
}));
vi.mock("../../../../features/integrations/api", async (original) => ({
  ...(await original<typeof import("../../../../features/integrations/api")>()),
  fetchInbound: data.fetchInbound,
}));
vi.mock("../../../../features/auth/api", async (original) => ({
  ...(await original<typeof import("../../../../features/auth/api")>()),
  forgotPassword: data.forgotPassword,
}));

import { ApiError } from "../../../../lib/api";
import { showAdmin } from "../testing";
import { PowerBiReportPage } from "./BiPages";
import { LogsAuditPage } from "./LogsAuditPage";
import { otherPages } from "./pages";
import { MyProfilePage, SupportTicketPage } from "./ProfilePages";
import { AutomationPage, FacilityPortalPage } from "./SetupPages";

vi.setConfig({ testTimeout: 30_000 });

const field = (name: string, label: string, kind = "text", required = false) => ({ name, label, kind, required, max_length: null, choices: [], minimum: null, maximum: null });
const emptyList = (owner: string, key: string, fields = [field("name", "Name")]) => ({
  list: { owner, key, label: key, unique: "", personal: false, fields },
  records: [],
});

beforeEach(() => {
  data.fetchPersonAccess.mockRejectedValue(new ApiError(403, "permission_denied", "no"));
  data.fetchRecords.mockImplementation((_tenant: string, owner: string, key: string) => Promise.resolve(emptyList(owner, key)));
  data.fetchMyRecords.mockImplementation((_tenant: string, owner: string, key: string) => Promise.resolve(emptyList(owner, key)));
});
afterEach(() => vi.clearAllMocks());

describe("Other Setup pages", () => {
  it("saves the Facility Portal settings", async () => {
    data.fetchPortalSettings.mockResolvedValue({
      everyone: false,
      document_kinds: ["invoice"],
      known_kinds: [
        { code: "invoice", label: "Invoices" },
        { code: "delivery", label: "Delivery tickets" },
      ],
      updated_at: null,
      updated_by: null,
    });
    data.savePortalSettings.mockResolvedValue({});
    showAdmin(<FacilityPortalPage />);
    fireEvent.click(await screen.findByLabelText("Delivery tickets", {}, { timeout: 10_000 }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(data.savePortalSettings).toHaveBeenCalledWith("t1", false, ["invoice", "delivery"]));
  });

  it("saves the after hours times", async () => {
    data.fetchSettings.mockResolvedValue({ quiet_start: "20:00", quiet_end: "08:00", keyword_replies: true, updated_at: null });
    data.saveSettings.mockResolvedValue({});
    showAdmin(<AutomationPage />);
    const start = await screen.findByLabelText("After Hours Start", {}, { timeout: 10_000 });
    fireEvent.change(start, { target: { value: "21:00" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(data.saveSettings).toHaveBeenCalledWith("t1", "21:00", "08:00", true));
  });

  it("shows a Power BI page with its old columns and the API's not set up answer", async () => {
    data.fetchRecords.mockResolvedValue(
      emptyList("reporting", "powerbi_reports", [field("report_name", "Report Name", "text", true), field("kind", "Kind", "choice"), field("report_id", "Report Id")]),
    );
    data.fetchBiReports.mockResolvedValue({ set_up: false, reports: [] });
    showAdmin(<PowerBiReportPage />);
    expect(await screen.findByRole("columnheader", { name: /Report Name/ }, { timeout: 10_000 })).toBeTruthy();
    expect(await screen.findByText(/Power BI is not set up/)).toBeTruthy();
    expect(screen.queryByText("Coming soon")).toBeNull();
  });
});

describe("Logs & Audit", () => {
  it("loads the HL7 log and shows the audit refusal", async () => {
    data.auditApiV1AdminAuditGet.mockRejectedValue(new ApiError(403, "staff_only", "Only Connect Answer staff can read this."));
    data.fetchInbound.mockResolvedValue({
      rows: [{ id: "m1", connection_id: "c1", kind: "adt", external_id: "MSG-42", status: "failed", status_reason: "No patient", received_at: "2026-11-30T10:00:00Z" }],
      total: 1,
    });
    showAdmin(<LogsAuditPage />);
    expect(await screen.findByText("Only Connect Answer staff can read this.", {}, { timeout: 10_000 })).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "HL7 Log" }));
    expect(await screen.findByText("MSG-42")).toBeTruthy();
  });
});

describe("Header pages", () => {
  it("My Profile sends a change password link", async () => {
    data.fetchMfa.mockResolvedValue({ authenticator: true, recovery_codes_left: 5 });
    data.fetchPasskeys.mockResolvedValue({ passkeys: [] });
    data.forgotPassword.mockResolvedValue(undefined);
    showAdmin(<MyProfilePage />, { path: "/classic/profile" });
    expect((await screen.findByLabelText("Email", {}, { timeout: 10_000 }) as HTMLInputElement).value).toBe("avery@example.test");
    fireEvent.click(screen.getByRole("button", { name: "Change Password" }));
    await waitFor(() => expect(data.forgotPassword).toHaveBeenCalledWith("", "avery@example.test"));
  });

  it("Support Ticket sends the old form as the person's own ticket", async () => {
    data.addMyRecord.mockResolvedValue({ id: "r1", active: true, values: {}, created_at: "2026-12-05T10:00:00Z", created_by: null, updated_at: null, updated_by: null });
    showAdmin(<SupportTicketPage />, { path: "/classic/support" });
    expect(await screen.findByRole("region", { name: "Support Ticket" }, { timeout: 10_000 })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Send/ }));
    expect(await screen.findByText("Subject is Required")).toBeTruthy();
    fireEvent.change(screen.getByLabelText(/Subject/), { target: { value: "Printer" } });
    fireEvent.change(screen.getByLabelText(/Description/), { target: { value: "It jams." } });
    fireEvent.click(screen.getByRole("button", { name: /Send/ }));
    await waitFor(() =>
      expect(data.addMyRecord).toHaveBeenCalledWith("t1", "identity", "support_tickets", {
        values: { from_email: "avery@example.test", subject: "Printer", description: "It jams.", files: [] },
      }),
    );
  });

  it("registers every page with something to show", () => {
    expect(otherPages.every((page) => page.lazy)).toBe(true);
  });
});

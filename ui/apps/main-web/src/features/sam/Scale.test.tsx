import { ToastProvider } from "@connect/ui-web";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  fetchMailboxes: vi.fn(),
  addMailbox: vi.fn(),
  fetchDeliverability: vi.fn(),
  clearMailboxPause: vi.fn(),
  fetchExperiments: vi.fn(),
  addVariant: vi.fn(),
  chooseVariant: vi.fn(),
  fetchBookingHook: vi.fn(),
  rotateBookingSecret: vi.fn(),
  fetchAgency: vi.fn(),
  fetchHeldOrganizations: vi.fn(),
  switchOrganization: vi.fn(),
}));
vi.mock("./scaleApi", async (original) => {
  const actual = await original<typeof import("./scaleApi")>();
  return { ...actual, ...api };
});
vi.mock("../../app/WorkspaceContext", () => ({ useWorkspace: () => ({ tenant: { id: "t1" } }) }));

import { AgencyPage } from "./AgencyPage";
import { BookingWebhookCard } from "./BookingWebhook";
import { ExperimentsCard } from "./CampaignScale";
import type { Campaign, CampaignStep } from "./campaignsApi";
import { ClientsSwitcher } from "./ClientsSwitcher";
import { DeliverabilityPanel, OtherMailboxes } from "./MailboxesPanel";
import type { Deliverability, MailboxItem } from "./scaleApi";

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function shown(ui: React.ReactElement) {
  return render(
    <MemoryRouter>
      <ToastProvider>{ui}</ToastProvider>
    </MemoryRouter>,
  );
}

const connection = {
  state: "connected",
  client_id: "",
  address: "sales@contoso.example.test",
  redirect_uri: "https://api.example.test/api/v1/outreach/google/callback",
  available: true,
  can_read: true,
  provider: "microsoft",
  mailbox_type: "own",
  connected_user: "",
  personal: false,
  microsoft_available: true,
  daily_cap_limit: null,
} as MailboxItem["connection"];

const mailboxes: MailboxItem[] = [
  { id: "", label: "Main mailbox", from_name: "Pat", signature: "", daily_cap: 25, is_default: true, connection, campaigns: [] },
  {
    id: "m2",
    label: "Sales team",
    from_name: "Sales at Example",
    signature: "",
    daily_cap: 40,
    is_default: false,
    connection,
    campaigns: ["Hospitals that run a DME"],
  },
];

const deliverability: Deliverability = {
  rules: { bounce_rate: 0.05, min_sends: 40, complaint_rate: 0.003, experiment_min_sends: 100 },
  mailboxes: [
    {
      key: "m2",
      label: "Sales team",
      address: "sales@contoso.example.test",
      domain: "contoso.example.test",
      connected: true,
      checks: [
        { name: "SPF", state: "ok", fix: "" },
        { name: "DKIM", state: "ok", fix: "" },
        { name: "DMARC", state: "missing", fix: 'Add a TXT record at _dmarc.contoso.example.test: "v=DMARC1; p=none".' },
      ],
      rates: [
        { days: 7, sends: 50, bounces: 4, complaints: 0, unsubscribes: 1, bounce_rate: 0.08, complaint_rate: 0, unsubscribe_rate: 0.02 },
        { days: 30, sends: 120, bounces: 4, complaints: 0, unsubscribes: 1, bounce_rate: 0.0333, complaint_rate: 0, unsubscribe_rate: 0.0083 },
      ],
      paused: true,
      pause_reason: "4 of the last 50 emails bounced (8 %, the limit is 5 %).",
      paused_at: "2026-12-09T15:00:00Z",
      fix: "Sam paused the campaigns sending from this mailbox to protect it. Then choose Clear the pause.",
      warning: "",
      forecast: {
        days: 30,
        daily_cap: 40,
        needed: [],
        over_days: 3,
        peak: 52,
        peak_day: "2026-12-14",
        warning: "On 3 of the next 30 days the campaigns on Sales team need more than its limit of 40 a day.",
      },
    },
  ],
};

describe("several mailboxes", () => {
  it("lists the other mailboxes with their limits and the campaigns on them", async () => {
    api.fetchMailboxes.mockResolvedValue({ items: mailboxes });
    shown(<OtherMailboxes canManage onChanged={() => undefined} />);
    expect(await screen.findByRole("heading", { name: /Sales team/ })).toBeTruthy();
    expect(screen.getByText(/at most 40 emails a day/)).toBeTruthy();
    expect(screen.getByText(/Used by: Hospitals that run a DME/)).toBeTruthy();
    expect(screen.queryByRole("heading", { name: /Main mailbox/ })).toBeNull();
  });

  it("adds a mailbox with its own From name and limit", async () => {
    api.fetchMailboxes.mockResolvedValue({ items: [mailboxes[0]] });
    api.addMailbox.mockResolvedValue(mailboxes[1]);
    shown(<OtherMailboxes canManage onChanged={() => undefined} />);
    fireEvent.click(await screen.findByRole("button", { name: "Add a mailbox" }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Sales team" } });
    fireEvent.change(screen.getByLabelText("From name"), { target: { value: "Sales at Example" } });
    fireEvent.change(screen.getByLabelText("Emails a day from this mailbox"), { target: { value: "40" } });
    fireEvent.click(screen.getByRole("button", { name: "Add mailbox" }));
    await waitFor(() =>
      expect(api.addMailbox).toHaveBeenCalledWith("t1", {
        label: "Sales team",
        from_name: "Sales at Example",
        signature: "",
        daily_cap: 40,
      }),
    );
  });
});

describe("deliverability", () => {
  it("shows the checks, the pause with its fix, the rates and the forecast warning", async () => {
    api.fetchDeliverability.mockResolvedValue(deliverability);
    api.clearMailboxPause.mockResolvedValue({ ...deliverability, mailboxes: [{ ...deliverability.mailboxes[0], paused: false }] });
    shown(<DeliverabilityPanel canManage />);
    expect(await screen.findByText(/Sam paused the campaigns on this mailbox/)).toBeTruthy();
    expect(screen.getByText(/4 of the last 50 emails bounced/)).toBeTruthy();
    expect(screen.getByText("DMARC: missing")).toBeTruthy();
    expect(screen.getByText(/_dmarc.contoso.example.test/)).toBeTruthy();
    expect(screen.getByText(/need more than its limit of 40 a day/)).toBeTruthy();
    expect(screen.getByText("4 (8.0%)")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Clear the pause" }));
    await waitFor(() => expect(api.clearMailboxPause).toHaveBeenCalledWith("t1", "m2"));
  });
});

describe("experiments", () => {
  const campaign = { id: "c1", state: "paused" } as Campaign;
  const steps = [{ position: 1, subject: "A question" }, { position: 2, subject: "Following up" }] as CampaignStep[];

  it("says how far an experiment has got and never picks a winner", async () => {
    api.fetchExperiments.mockResolvedValue({
      min_sends: 100,
      items: [
        {
          position: 1,
          kind: "subject",
          variant_subject: "A quicker question",
          variant_body: "",
          a: { arm: "A", sends: 140, replies: 0, positive: 0, meetings: 0, reply_rate: null },
          b: { arm: "B", sends: 99, replies: 0, positive: 0, meetings: 0, reply_rate: null },
          ready: false,
          note: "Not enough sends yet (99 of 100).",
        },
      ],
    });
    shown(<ExperimentsCard campaign={campaign} steps={steps} canChange onChanged={() => undefined} />);
    expect(await screen.findByText("Not enough sends yet (99 of 100).")).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.getByRole("button", { name: "Keep version A" })).toBeTruthy();
    expect(screen.queryByText(/winner/i)).toBeNull();
  });

  it("adds a version B of one email", async () => {
    api.fetchExperiments.mockResolvedValue({ min_sends: 100, items: [] });
    api.addVariant.mockResolvedValue({ min_sends: 100, items: [] });
    shown(<ExperimentsCard campaign={campaign} steps={steps} canChange onChanged={() => undefined} />);
    fireEvent.click(await screen.findByRole("button", { name: "Try a version B" }));
    fireEvent.change(screen.getByLabelText(/Version B/), { target: { value: "A quicker question" } });
    fireEvent.click(screen.getByRole("button", { name: "Add version B" }));
    await waitFor(() =>
      expect(api.addVariant).toHaveBeenCalledWith("t1", "c1", 1, { kind: "subject", text: "A quicker question" }),
    );
  });
});

describe("booking events", () => {
  it("shows the webhook address and the new secret once", async () => {
    api.fetchBookingHook.mockResolvedValue({
      url: "https://api.example.test/api/v1/outreach/booking/t1",
      configured: false,
      rotated_at: null,
      available: true,
      signature_header: "X-Connect-Signature",
      secret: "",
    });
    api.rotateBookingSecret.mockResolvedValue({
      url: "https://api.example.test/api/v1/outreach/booking/t1",
      configured: true,
      rotated_at: "2026-12-09T15:00:00Z",
      available: true,
      signature_header: "X-Connect-Signature",
      secret: "whsec_abc",
    });
    shown(<BookingWebhookCard canManage />);
    expect(await screen.findByDisplayValue("https://api.example.test/api/v1/outreach/booking/t1")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Make the secret" }));
    expect(await screen.findByText("whsec_abc")).toBeTruthy();
    expect(screen.getByText(/never shows it again/)).toBeTruthy();
  });
});

describe("agencies", () => {
  it("lists each client this browser is signed in to", async () => {
    api.fetchAgency.mockResolvedValue({
      items: [
        {
          name: "Acme Supply",
          code: "CA-A",
          active: true,
          summary: { hired: true, live_campaigns: 2, sends_today: 14, needs_person: 1, paused_by_deliverability: 1, test_mode: false },
        },
        { name: "Bright Medical", code: "CA-B", active: false, summary: null },
      ],
    });
    shown(<AgencyPage />);
    expect(await screen.findByRole("rowheader", { name: /Acme Supply/ })).toBeTruthy();
    expect(screen.getByText("14")).toBeTruthy();
    expect(screen.getByText("Could not be read just now.")).toBeTruthy();
  });

  it("shows the Clients switcher only for more than one organization", async () => {
    api.fetchHeldOrganizations.mockResolvedValue({ items: [{ name: "Acme Supply", code: "CA-A", active: true }] });
    const { unmount } = shown(<ClientsSwitcher />);
    await waitFor(() => expect(api.fetchHeldOrganizations).toHaveBeenCalled());
    expect(screen.queryByLabelText("Clients")).toBeNull();
    unmount();
    api.fetchHeldOrganizations.mockResolvedValue({
      items: [
        { name: "Acme Supply", code: "CA-A", active: true },
        { name: "Bright Medical", code: "CA-B", active: false },
      ],
    });
    shown(<ClientsSwitcher />);
    const picker = (await screen.findByRole("combobox", { name: "Clients" })) as HTMLSelectElement;
    expect(picker.value).toBe("CA-A");
    expect(screen.getByRole("link", { name: "Agency overview" })).toBeTruthy();
  });
});

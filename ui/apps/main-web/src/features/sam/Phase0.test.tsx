import { ToastProvider } from "@connect/ui-web";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  saveSamSettings: vi.fn(),
  fetchSend: vi.fn(),
  fetchGroups: vi.fn(),
  fetchEmails: vi.fn(),
}));
vi.mock("./api", async (original) => {
  const actual = await original<typeof import("./api")>();
  return { ...actual, ...api };
});
vi.mock("../../app/WorkspaceContext", () => ({ useWorkspace: () => ({ tenant: { id: "t1" } }) }));

import type { SamOverview, SamSettings, SendOverview } from "./api";
import { SettingsForm } from "./SamPage";
import { SendTab } from "./SendTab";

function show(children: ReactNode) {
  render(
    <MemoryRouter>
      <ToastProvider>{children}</ToastProvider>
    </MemoryRouter>,
  );
}

afterEach(() => vi.clearAllMocks());

const settings: SamSettings = {
  agent_name: "Sam",
  business_name: "Example Co",
  from_name: "Pat",
  reply_to: "",
  mailing_address: "1 Main St",
  time_zone: "America/New_York",
  mode: "manual",
  test_mode: false,
  test_address: "",
  follow_up_gap_days: 3,
  max_touches: 5,
  daily_cap: 25,
  window_start: "08:00",
  window_end: "17:00",
  running: false,
  track_opens: true,
  summary: "off",
  signature: "",
  booking_url: "",
  append_booking: true,
  hot_on: [],
  notify_emails: [],
  report_emails: [],
  weekly_report: true,
  send_days: [0, 1, 2, 3, 4],
};

const sam: SamOverview = {
  hired: true,
  paid: true,
  hired_at: "2026-11-17T15:00:00Z",
  can_manage: true,
  settings,
  checklist: null,
  active_leads: 0,
  stopped_leads: 0,
  template_saved: false,
  time_zones: ["America/New_York"],
};

const box = (name: string) => screen.getByRole("checkbox", { name }) as HTMLInputElement;

describe("Sending days", () => {
  it("shows Monday to Friday ticked and saves Saturday when it is added", async () => {
    api.saveSamSettings.mockResolvedValue({ ...sam, settings: { ...settings, send_days: [0, 1, 2, 3, 4, 5] } });
    show(<SettingsForm sam={sam} onSaved={vi.fn()} />);
    expect(box("Monday").checked).toBe(true);
    expect(box("Friday").checked).toBe(true);
    expect(box("Saturday").checked).toBe(false);
    fireEvent.click(box("Saturday"));
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(api.saveSamSettings).toHaveBeenCalledTimes(1));
    expect(api.saveSamSettings.mock.calls[0]?.[1].send_days).toEqual([0, 1, 2, 3, 4, 5]);
  });

  it("will not save with no day ticked, and says why", () => {
    show(<SettingsForm sam={{ ...sam, settings: { ...settings, send_days: [2] } }} onSaved={vi.fn()} />);
    fireEvent.click(box("Wednesday"));
    expect(screen.getByText("Choose at least one day Sam may send on.").getAttribute("role")).toBe("alert");
    expect((screen.getByRole("button", { name: "Save settings" }) as HTMLButtonElement).disabled).toBe(true);
    expect(api.saveSamSettings).not.toHaveBeenCalled();
  });
});

describe("Send tab", () => {
  const overview: SendOverview = {
    blockers: [],
    test_mode: false,
    test_address: "",
    waiting: 0,
    follow_ups_due: 0,
    running: false,
    mode: "manual",
    sent_today: 1,
    daily_cap: 25,
    remaining_today: 24,
    next_run: 0,
    recent: [
      {
        id: "s1",
        to_address: "lee@acme.test",
        subject: "Quick question",
        status: "unknown",
        is_test: false,
        error: "",
        created_at: "2026-11-17T15:00:00Z",
      },
    ],
    test_blockers: [],
  };

  it("shows a stuck email as unknown while the Sent folder is checked", async () => {
    api.fetchSend.mockResolvedValue(overview);
    api.fetchGroups.mockResolvedValue([]);
    api.fetchEmails.mockResolvedValue({ items: [] });
    show(<SendTab canManage go={vi.fn()} onChanged={vi.fn()} />);
    expect(await screen.findByText("Unknown — checking Sent folder")).toBeTruthy();
    expect(screen.getByText(/will not send it again/)).toBeTruthy();
  });

  it("shows the legal reason Sam cannot start, and keeps Start switched off", async () => {
    api.fetchSend.mockResolvedValue({
      ...overview,
      recent: [],
      blockers: ["Add your mailing address in Settings. Every email must show it."],
    });
    api.fetchGroups.mockResolvedValue([]);
    api.fetchEmails.mockResolvedValue({ items: [] });
    show(<SendTab canManage go={vi.fn()} onChanged={vi.fn()} />);
    expect((await screen.findAllByText(/Add your mailing address in Settings/)).length).toBeGreaterThan(0);
    expect((screen.getByRole("button", { name: "Start Sam" }) as HTMLButtonElement).disabled).toBe(true);
  });
});

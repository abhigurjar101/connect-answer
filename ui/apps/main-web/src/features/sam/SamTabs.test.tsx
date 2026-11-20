import { ApiError } from "@connect/api-client";
import { ToastProvider } from "@connect/ui-web";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  fetchFollowUps: vi.fn(),
  saveFollowUp: vi.fn(),
  deleteFollowUp: vi.fn(),
  fetchHandoffs: vi.fn(),
  updateHandoff: vi.fn(),
  saveSamSettings: vi.fn(),
  fetchReplies: vi.fn(),
  fetchMailbox: vi.fn(),
  checkReplies: vi.fn(),
  fetchSend: vi.fn(),
  fetchGroups: vi.fn(),
  fetchEmails: vi.fn(),
  runSendTo: vi.fn(),
  sendTestOf: vi.fn(),
  startSending: vi.fn(),
  pauseSending: vi.fn(),
}));
vi.mock("./api", async (original) => {
  const actual = await original<typeof import("./api")>();
  return { ...actual, ...api };
});
vi.mock("../../app/WorkspaceContext", () => ({ useWorkspace: () => ({ tenant: { id: "t1" } }) }));

import type { Handoff, SamOverview, SendOverview } from "./api";
import { FollowUps } from "./FollowUps";
import { HotLeadsTab } from "./HotLeadsTab";
import { RepliesTab } from "./RepliesTab";
import { SendTab } from "./SendTab";

const busy = () => new ApiError(503, "unavailable", "The server is busy. Try again in a minute.");

function show(children: ReactNode) {
  render(<ToastProvider>{children}</ToastProvider>);
}

/** The toast that holds this text. */
async function toastWith(text: string | RegExp): Promise<HTMLElement> {
  return (await screen.findByText(text)).closest(".toast") as HTMLElement;
}

afterEach(() => vi.clearAllMocks());

describe("Follow-ups", () => {
  it("says a follow-up was saved, and keeps what was typed when saving fails", async () => {
    api.fetchFollowUps.mockResolvedValue({ items: [], max_touches: 4 });
    api.saveFollowUp
      .mockRejectedValueOnce(busy())
      .mockResolvedValueOnce({ items: [{ touch: 2, subject: "Checking in", body: "Any thoughts?" }], max_touches: 4 });
    show(<FollowUps gapDays={3} canManage />);
    fireEvent.click(await screen.findByRole("button", { name: "Add follow-up 1" }));
    fireEvent.change(screen.getByLabelText("Subject"), { target: { value: "Checking in" } });
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "Any thoughts?" } });
    fireEvent.click(screen.getByRole("button", { name: "Save email 2" }));

    const failed = await toastWith(/Email 2 was not saved\./);
    expect(failed.textContent).toContain("The server is busy");
    expect((screen.getByLabelText("Subject") as HTMLInputElement).value).toBe("Checking in");

    fireEvent.click(within(failed).getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Email 2 saved.")).toBeTruthy();
    expect(api.saveFollowUp).toHaveBeenCalledTimes(2);
  });

  it("offers to try again when the follow-ups do not load", async () => {
    api.fetchFollowUps.mockRejectedValueOnce(busy()).mockResolvedValueOnce({ items: [], max_touches: 4 });
    show(<FollowUps gapDays={3} canManage />);
    expect(await screen.findByText(/The follow-ups didn't load\./)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: "Follow-ups" })).toBeTruthy();
  });
});

describe("Hot leads", () => {
  const hot: Handoff = {
    id: "h1",
    lead_id: "l1",
    lead_email: "dana@clinic.test",
    lead_name: "Dana Reyes",
    company: "Clinic",
    status: "new",
    meeting_at: null,
    what_they_said: "Sounds good",
    created_at: "2026-11-19T15:00:00Z",
    reason: "interested",
    team_replied_at: null,
    reminded_at: null,
    notified_at: null,
  };
  const sam = {
    can_manage: true,
    settings: { hot_on: ["interested"], notify_emails: ["owner@clinic.test"] },
  } as unknown as SamOverview;

  it("names the lead in the toast after accepting it", async () => {
    api.fetchHandoffs.mockResolvedValue({ items: [hot] });
    api.updateHandoff.mockResolvedValue(undefined);
    show(<HotLeadsTab sam={sam} onSaved={vi.fn()} onChanged={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Accept" }));
    expect(await screen.findByText("Dana Reyes is yours now.")).toBeTruthy();
    expect(api.updateHandoff).toHaveBeenCalledWith("t1", "h1", "accept", undefined);
  });

  it("says when the hot lead settings were not saved", async () => {
    api.fetchHandoffs.mockResolvedValue({ items: [] });
    api.saveSamSettings.mockRejectedValueOnce(busy());
    show(<HotLeadsTab sam={sam} onSaved={vi.fn()} onChanged={vi.fn()} />);
    fireEvent.click(await screen.findByText("What makes a lead hot, and who is told"));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    const failed = await toastWith(/Hot lead settings were not saved\./);
    expect(within(failed).getByRole("button", { name: "Try again" })).toBeTruthy();
  });
});

describe("Replies", () => {
  it("reports what a check found in a toast", async () => {
    api.fetchReplies.mockResolvedValue({ items: [] });
    api.fetchMailbox.mockResolvedValue({ can_read: true });
    api.checkReplies.mockResolvedValue({ found: 2, reason: "" });
    show(<RepliesTab canManage go={vi.fn()} onChanged={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Check now" }));
    expect(await screen.findByText("2 new replies.")).toBeTruthy();
  });
});

describe("Send", () => {
  const overview: SendOverview = {
    blockers: [],
    test_mode: false,
    test_address: "",
    waiting: 5,
    follow_ups_due: 0,
    running: false,
    mode: "manual",
    sent_today: 0,
    daily_cap: 50,
    remaining_today: 50,
    next_run: 5,
    recent: [],
    test_blockers: [],
  };

  it("does not offer to send again when a run fails part way", async () => {
    api.fetchSend.mockResolvedValue(overview);
    api.fetchGroups.mockResolvedValue([]);
    api.fetchEmails.mockResolvedValue({ items: [] });
    api.runSendTo.mockRejectedValueOnce(busy());
    show(<SendTab canManage go={vi.fn()} onChanged={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Send to 5 leads" }));
    fireEvent.click(screen.getByRole("button", { name: "Yes, send" }));
    const failed = await toastWith(/The run stopped\./);
    expect(failed.textContent).toContain("Check what was sent");
    expect(within(failed).queryByRole("button", { name: "Try again" })).toBeNull();
    await waitFor(() => expect(api.fetchSend).toHaveBeenCalledTimes(2));
  });
});

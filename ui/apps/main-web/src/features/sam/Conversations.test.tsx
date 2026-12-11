import { ToastProvider } from "@connect/ui-web";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const sam = vi.hoisted(() => ({
  fetchReplies: vi.fn(),
  fetchMailbox: vi.fn(),
  checkReplies: vi.fn(),
}));
vi.mock("./api", async (original) => {
  const actual = await original<typeof import("./api")>();
  return { ...actual, ...sam };
});
const talk = vi.hoisted(() => ({
  fetchReviews: vi.fn(),
  approveReview: vi.fn(),
  dismissReview: vi.fn(),
  checkReview: vi.fn(),
  fetchAutonomy: vi.fn(),
  setAutonomy: vi.fn(),
  fetchCampaignReport: vi.fn(),
}));
vi.mock("./conversationsApi", async (original) => {
  const actual = await original<typeof import("./conversationsApi")>();
  return { ...actual, ...talk };
});
vi.mock("../../app/WorkspaceContext", () => ({ useWorkspace: () => ({ tenant: { id: "t1" } }) }));

import { AutonomyPanel, WhatWeNoticed } from "./Conversations";
import type { Autonomy, ReplyReview } from "./conversationsApi";
import { RepliesTab } from "./RepliesTab";

function review(changes: Partial<ReplyReview> = {}): ReplyReview {
  return {
    id: "v1",
    reply_id: "r1",
    lead_id: "l1",
    lead_email: "avery@hospital-001.example.test",
    lead_name: "Avery Abbot",
    company: "Example General 1",
    subject: "Re: Is your DME ready?",
    snippet: "How long does the free review take?",
    received_at: "2026-12-08T15:00:00Z",
    kind: "question",
    kind_label: "Question",
    confidence: 0.92,
    source: "ai",
    evidence: ["How long does the free review take?"],
    summary: "They ask how long the review takes.",
    next_step: "",
    return_on: null,
    referral_name: "",
    referral_email: "",
    topics: [],
    draft_subject: "Re: Is your DME ready?",
    draft_body: "About two weeks. Pat",
    level: "suggest",
    state: "waiting",
    why: "Waiting for your approval.",
    person_kind: "",
    agreed: null,
    campaign_id: "c1",
    created_at: "2026-12-08T15:01:00Z",
    ...changes,
  };
}

const reply = {
  id: "r1",
  lead_id: "l1",
  lead_email: "avery@hospital-001.example.test",
  lead_name: "Avery Abbot",
  subject: "Re: Is your DME ready?",
  snippet: "How long does the free review take?",
  kind: "question",
  received_at: "2026-12-08T15:00:00Z",
  by_hand: false,
};

function wrap(node: React.ReactNode) {
  return render(<ToastProvider>{node}</ToastProvider>);
}

afterEach(() => vi.clearAllMocks());

describe("Replies with Sam's reading", () => {
  it("shows a draft waiting for approval and sends only the approved words", async () => {
    sam.fetchReplies.mockResolvedValue({ items: [reply], kinds: [] });
    sam.fetchMailbox.mockResolvedValue({ can_read: true });
    talk.fetchReviews.mockResolvedValue({ items: [review()], kinds: {} });
    talk.approveReview.mockResolvedValue(review({ state: "sent" }));
    wrap(<RepliesTab canManage go={() => undefined} onChanged={() => undefined} />);

    const needs = await screen.findByRole("region", { name: "Replies needing you" });
    expect(within(needs).getByText("Sam: Question · 92% sure")).toBeTruthy();
    expect(within(needs).getByText(/How long does the free review take\?/, { selector: "li" })).toBeTruthy();
    expect(talk.approveReview).not.toHaveBeenCalled();

    const draft = within(needs).getByLabelText(/Sam's answer/);
    fireEvent.change(draft, { target: { value: "About two weeks, start to finish. Pat" } });
    fireEvent.click(within(needs).getByRole("button", { name: "Approve and send" }));
    await waitFor(() =>
      expect(talk.approveReview).toHaveBeenCalledWith("t1", "v1", "About two weeks, start to finish. Pat"),
    );
  });

  it("lets a person say whether Sam read a Shadow reply right", async () => {
    sam.fetchReplies.mockResolvedValue({ items: [reply], kinds: [] });
    sam.fetchMailbox.mockResolvedValue({ can_read: true });
    talk.fetchReviews.mockResolvedValue({
      items: [review({ state: "shadow", level: "shadow", draft_body: "" })],
      kinds: {},
    });
    talk.checkReview.mockResolvedValue(review({ state: "shadow", person_kind: "question", agreed: true }));
    wrap(<RepliesTab canManage go={() => undefined} onChanged={() => undefined} />);

    expect(await screen.findByText("Sam: Question · 92% sure")).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Replies needing you" })).toBeNull();
    fireEvent.change(screen.getByLabelText(/What this reply really was/), { target: { value: "question" } });
    await waitFor(() => expect(talk.checkReview).toHaveBeenCalledWith("t1", "v1", "question"));
    expect(await screen.findByText("You agreed.")).toBeTruthy();
  });

  it("still shows the replies when Sam's readings cannot load", async () => {
    sam.fetchReplies.mockResolvedValue({ items: [reply], kinds: [] });
    sam.fetchMailbox.mockResolvedValue({ can_read: true });
    talk.fetchReviews.mockRejectedValue(new Error("no"));
    wrap(<RepliesTab canManage go={() => undefined} onChanged={() => undefined} />);
    expect(await screen.findByText("Avery Abbot")).toBeTruthy();
  });
});

describe("Sam's autonomy", () => {
  const autonomy: Autonomy = {
    rule: "A kind moves up only when Sam agreed with your team at least 95% of the time over at least 20 checked replies.",
    never: "Sam never answers by itself about pricing or contracts.",
    rows: [
      {
        kind: "question",
        label: "Question",
        level: "shadow",
        level_label: "Shadow",
        highest: "suggest",
        compared: 12,
        agreed: 11,
        percent: 91.7,
        basis: "",
        next_level: "suggest",
        blocked: "Needs at least 20 replies checked in Shadow; 12 so far.",
      },
      {
        kind: "out_of_office",
        label: "Out of office",
        level: "suggest",
        level_label: "Suggest",
        highest: "automatic",
        compared: 40,
        agreed: 40,
        percent: 100,
        basis: "",
        next_level: "automatic",
        blocked: "",
      },
    ],
  };

  it("shows the numbers and keeps a level shut until it is earned", async () => {
    talk.fetchAutonomy.mockResolvedValue(autonomy);
    talk.setAutonomy.mockResolvedValue(autonomy);
    wrap(<AutonomyPanel canManage />);
    expect(await screen.findByText("91.7% (11 of 12)")).toBeTruthy();
    expect(screen.getByText(/Suggest not yet: Needs at least 20/)).toBeTruthy();
    const question = screen.getByLabelText("Level for Question replies");
    const suggest = within(question).getByRole("option", { name: "Suggest" }) as HTMLOptionElement;
    expect(suggest.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Level for Out of office replies"), { target: { value: "automatic" } });
    await waitFor(() => expect(talk.setAutonomy).toHaveBeenCalledWith("t1", "out_of_office", "automatic"));
  });

  it("is read only for people who are not administrators", async () => {
    talk.fetchAutonomy.mockResolvedValue(autonomy);
    wrap(<AutonomyPanel canManage={false} />);
    const select = (await screen.findByLabelText("Level for Question replies")) as HTMLSelectElement;
    expect(select.disabled).toBe(true);
  });
});

describe("What we noticed", () => {
  it("shows clicks as clicks, opens as a signal and suggestions as recommendations", async () => {
    talk.fetchCampaignReport.mockResolvedValue({
      steps: [
        {
          step: 1,
          sent: 120,
          replies: 6,
          positive: 3,
          booking_clicks: 2,
          opens: 40,
          reply_rate: 5,
          positive_rate: 50,
        },
      ],
      sent: 120,
      replies: 6,
      positive: 3,
      booking_clicks: 2,
      opens: 40,
      reply_rate: 5,
      notes: ["2 clicks on your booking link. These are clicks, not meetings: Sam cannot see your calendar."],
      suggestions: ["Email 3 has had no replies from 60 sent."],
    });
    wrap(<WhatWeNoticed campaignId="c1" />);
    expect(await screen.findByText(/clicks, not meetings/)).toBeTruthy();
    expect(screen.getByText("Opens (signal only)")).toBeTruthy();
    expect(screen.getByText("Recommendations only. Sam never changes a campaign by itself.")).toBeTruthy();
    expect(screen.getByText("6 (5%)")).toBeTruthy();
  });
});

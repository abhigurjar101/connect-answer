import { ToastProvider } from "@connect/ui-web";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  fetchCampaigns: vi.fn(),
  fetchCampaign: vi.fn(),
  runIntake: vi.fn(),
  simulateCampaign: vi.fn(),
  approveCheckpoint: vi.fn(),
  applyMergeFields: vi.fn(),
  launchCampaign: vi.fn(),
  fetchCampaignToday: vi.fn(),
  pauseCampaign: vi.fn(),
  resumeCampaign: vi.fn(),
  updateCampaign: vi.fn(),
}));
vi.mock("./campaignsApi", async (original) => {
  const actual = await original<typeof import("./campaignsApi")>();
  return { ...actual, ...api };
});
vi.mock("../../app/WorkspaceContext", () => ({ useWorkspace: () => ({ tenant: { id: "t1" } }) }));

import type { Campaign, CampaignDetail, IntakeResult, Simulation } from "./campaignsApi";
import { CampaignsTab } from "./CampaignsTab";

const policy = {
  new_per_day: 5,
  total_per_day: 25,
  send_days: [0, 1, 2, 3, 4],
  holidays: [],
  start_on: null,
  end_on: null,
  org_limit: 1,
  minimum_certainty: "pattern",
};

function campaign(changes: Partial<Campaign> = {}): Campaign {
  return {
    id: "c1",
    name: "Hospitals that run a DME",
    purpose: "sales",
    audience_rule: 'campaign = "Hospitals that run a DME"',
    state: "draft",
    version: 1,
    content_mode: "exact",
    policy,
    closure_wait: 5,
    closure_unit: "business",
    second_approver_required: false,
    hold_reason: "",
    ai_written: false,
    apply_to: "new_only",
    is_default: false,
    launched_at: null,
    counts: { eligible: 82, held: 22 },
    ...changes,
  };
}

const defaultCampaign = campaign({
  id: "t1",
  name: "Default campaign",
  is_default: true,
  counts: { in_sequence: 3 },
});

const simulation: Simulation = {
  days: [
    { day: "2026-12-07", sending_day: true, first: 5, follow_up: 0, total: 5 },
    { day: "2026-12-12", sending_day: false, first: 0, follow_up: 0, total: 0 },
    { day: "2026-12-28", sending_day: true, first: 5, follow_up: 15, total: 20 },
  ],
  timelines: [
    {
      enrolment_id: "e1",
      email: "avery.abbot@hospital-001.example.test",
      name: "Avery Abbot",
      sends: [
        { step: 1, day: "2026-12-07" },
        { step: 2, day: "2026-12-14" },
      ],
      outcome: "in_sequence",
      finished_on: null,
    },
  ],
  peak: 20,
  peak_day: "2026-12-28",
  total: 25,
  not_started: 0,
  notes: [],
};

const detail: CampaignDetail = {
  campaign: campaign(),
  steps: [
    {
      position: 1,
      delay: 0,
      unit: "business",
      template_key: "k1",
      template_version: 1,
      name: "Email 1",
      subject: "Is your DME ready?",
      body: "Hi [First Name],\n\nA question.\n\nSincerely,\nPat Morgan",
      signature: "Sincerely,\nPat Morgan",
      locked: true,
      valid_until: null,
      source_document: "DME hospital email series.docx",
      ai_written: false,
      placeholders: ["[First Name]"],
      merged_subject: "Is your DME ready?",
      merged_body: "Hi {{firstName}},\n\nA question.\n\nSincerely,\nPat Morgan",
      expired: false,
    },
  ],
  checkpoints: [
    { checkpoint: "audience", approved: true, approved_by: "u1", approved_at: "2026-12-07T14:00:00Z" },
    { checkpoint: "message", approved: false, approved_by: null, approved_at: null },
    { checkpoint: "schedule", approved: false, approved_by: null, approved_at: null },
  ],
  launch_gaps: ["Approve the Message checkpoint.", "Approve the Schedule checkpoint."],
  warnings: [],
  held_reasons: [{ reason: "Notes say: verify first. Check before sending.", count: 12 }],
  default_steps: [],
};

const plan: IntakeResult = {
  summary: "131 contacts in four groups. You gave me emails for two of them.",
  questions: [{ key: "new_per_day", text: "How many new contacts should Sam start each day?", suggestion: "5" }],
  warnings: [],
  files: [{ name: "contacts.csv", kind: "contacts" }],
  campaigns: [
    {
      name: "Hospitals that run a DME",
      purpose: "sales",
      group: "Hospitals that run a DME",
      audience_rule: "",
      contacts: 104,
      eligible: 82,
      held: 22,
      held_reasons: [{ reason: "Notes say: verify first. Check before sending.", count: 12 }],
      backups: 0,
      emails: [],
      needs_draft: false,
      hold_reason: "",
      warnings: [],
      delay: 5,
      delay_unit: "business",
    },
  ],
  new_per_day: 5,
  total_per_day: 25,
  saved: false,
  campaign_ids: [],
  leads_added: 0,
  notes: [],
};

function show(canManage = true) {
  render(
    <ToastProvider>
      <CampaignsTab canManage={canManage} />
    </ToastProvider>,
  );
}

afterEach(() => vi.clearAllMocks());

describe("Campaigns", () => {
  it("lists the default campaign as how Sam works today", async () => {
    api.fetchCampaigns.mockResolvedValue([defaultCampaign, campaign()]);
    show();
    expect(await screen.findByText("Default campaign")).toBeTruthy();
    expect(screen.getByText("· how Sam works today")).toBeTruthy();
    expect(screen.getByText("Waiting for approval")).toBeTruthy();
  });

  it("reads the files, answers in plain words, asks its questions and saves the plan", async () => {
    api.fetchCampaigns.mockResolvedValue([defaultCampaign]);
    api.runIntake
      .mockResolvedValueOnce(plan)
      .mockResolvedValueOnce({ ...plan, saved: true, campaign_ids: ["c1"] });
    api.fetchCampaign.mockResolvedValue(detail);
    api.simulateCampaign.mockResolvedValue(simulation);
    show();
    fireEvent.change(await screen.findByLabelText("In your words"), {
      target: { value: "Email the hospitals with my four emails" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Read and plan" }));
    expect(await screen.findByText(/131 contacts in four groups/)).toBeTruthy();
    const question = screen.getByLabelText("How many new contacts should Sam start each day?") as HTMLInputElement;
    expect(question.value).toBe("5");
    fireEvent.change(question, { target: { value: "4" } });
    fireEvent.click(screen.getByRole("button", { name: "Save the plan for review" }));
    await waitFor(() => expect(api.runIntake).toHaveBeenCalledTimes(2));
    expect(api.runIntake.mock.calls[1]?.[1]).toMatchObject({ save: true, answers: { new_per_day: "4" } });
    expect(await screen.findByRole("heading", { name: /1\. Audience/ })).toBeTruthy();
  });

  it("plans from one sentence: asks only for the list, shows Sam's strategy and keeps it on save", async () => {
    api.fetchCampaigns.mockResolvedValue([defaultCampaign]);
    const strategy = JSON.stringify({
      purpose: "sales",
      summary: "Two short series: nursing leaders and finance leaders.",
      audiences: [],
      steps: 2,
      delay_days: 4,
      new_per_day: 3,
      success_measure: "Replies and booked calls, not opens.",
    });
    const asked: IntakeResult = {
      ...plan,
      summary: "I did not find any contacts yet.",
      campaigns: [],
      questions: [{ key: "contacts", text: "Who should Sam write to?", suggestion: "" }],
    };
    const planned: IntakeResult = {
      ...plan,
      summary: "Two short series. I split the list into Nursing leaders (3).",
      questions: [],
      strategy,
      campaigns: [
        {
          ...plan.campaigns[0]!,
          name: "Nursing leaders",
          emails: [],
          needs_draft: true,
          hold_reason: "Sam wrote these emails from your Brain.",
          value: "A free review of their DME program.",
          steps: 2,
        },
      ],
    };
    api.runIntake
      .mockResolvedValueOnce(asked)
      .mockResolvedValueOnce(planned)
      .mockResolvedValueOnce({ ...planned, saved: true, campaign_ids: ["c1"] });
    api.fetchCampaign.mockResolvedValue(detail);
    api.simulateCampaign.mockResolvedValue(simulation);
    show();
    fireEvent.change(await screen.findByLabelText("In your words"), {
      target: { value: "Book meetings with nursing and finance leaders" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Read and plan" }));
    const list = await screen.findByLabelText("Who should Sam write to?");
    fireEvent.change(list, { target: { value: "Ana Ruiz, ana@hospital.example.test, Director of Nursing" } });
    fireEvent.click(screen.getByRole("button", { name: "Update the plan" }));
    expect(await screen.findByText(/Sam's strategy:/)).toBeTruthy();
    expect(api.runIntake.mock.calls[1]?.[1]).toMatchObject({
      save: false,
      answers: { contacts: "Ana Ruiz, ana@hospital.example.test, Director of Nursing" },
    });
    expect(screen.getByText("A free review of their DME program.")).toBeTruthy();
    expect(screen.getByText("Sam drafts 2 emails (AI-written)")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Save the plan for review" }));
    await waitFor(() => expect(api.runIntake).toHaveBeenCalledTimes(3));
    expect(api.runIntake.mock.calls[2]?.[1]).toMatchObject({ save: true, answers: { strategy } });
  });

  it("shows the three checkpoints, the exact copy beside the merge-field version, and why launch waits", async () => {
    api.fetchCampaigns.mockResolvedValue([campaign()]);
    api.fetchCampaign.mockResolvedValue(detail);
    api.simulateCampaign.mockResolvedValue(simulation);
    api.approveCheckpoint.mockResolvedValue({
      ...detail,
      checkpoints: detail.checkpoints.map((item) => ({ ...item, approved: true })),
      launch_gaps: [],
    });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Review: Hospitals that run a DME" }));
    expect(await screen.findByRole("heading", { name: /2\. Message/ })).toBeTruthy();
    expect(screen.getByRole("heading", { name: /3\. Schedule/ })).toBeTruthy();
    expect(screen.getByText(/Notes say: verify first/)).toBeTruthy();

    const email = screen.getByRole("article", { name: "Email 1" });
    expect(within(email).getByText(/Hi \[First Name\],/)).toBeTruthy();
    fireEvent.click(within(email).getByRole("button", { name: "With merge fields" }));
    expect(within(email).getByText(/Hi \{\{firstName\}\},/)).toBeTruthy();

    const missing = await screen.findByRole("list", { name: "Still missing" });
    expect(within(missing).getByText("Approve the Message checkpoint.")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Launch" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByLabelText("Emails per day for the next 30 days")).toBeTruthy();
    expect(screen.getByText(/Busiest day: 20 emails/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Approve Message" }));
    await waitFor(() => expect(api.approveCheckpoint).toHaveBeenCalledWith("t1", "c1", "message"));
    await waitFor(() =>
      expect((screen.getByRole("button", { name: "Launch" }) as HTMLButtonElement).disabled).toBe(false),
    );
  });

  it("keeps locked copy's own subjects unless the client switches threading on, and says what changes", async () => {
    const two = {
      ...detail,
      steps: [detail.steps[0]!, { ...detail.steps[0]!, position: 2, name: "Email 2", subject: "Following up" }],
    };
    api.fetchCampaigns.mockResolvedValue([campaign()]);
    api.fetchCampaign.mockResolvedValue(two);
    api.simulateCampaign.mockResolvedValue(simulation);
    api.updateCampaign.mockResolvedValue({ ...two, campaign: campaign({ thread_follow_ups: true }) });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Review: Hospitals that run a DME" }));
    const toggle = (await screen.findByLabelText("Send follow-ups as replies under the first email")) as HTMLInputElement;
    expect(toggle.checked).toBe(false);
    expect(screen.getByText(/Off: each email goes with the subject you wrote/)).toBeTruthy();
    fireEvent.click(toggle);
    await waitFor(() => expect(api.updateCampaign).toHaveBeenCalledWith("t1", "c1", { thread_follow_ups: true }));
    expect(
      await screen.findByText(/every follow-up's subject becomes "Re: Is your DME ready\?" instead of the subject you wrote/),
    ).toBeTruthy();
  });

  it("shows today, the next seven days, replies and held people after launch, and pauses", async () => {
    const live = campaign({ state: "live", counts: { in_sequence: 10, replied: 1, held: 2 } });
    api.fetchCampaigns.mockResolvedValue([live]);
    api.fetchCampaignToday.mockResolvedValue({
      campaign: live,
      sent_today: 7,
      first_today: 5,
      next_days: simulation,
      replied: [
        {
          id: "e9",
          lead_id: "l9",
          email: "drew@hospital-009.example.test",
          name: "Drew Ellis",
          company: "Example General 9",
          state: "replied",
          reason: "Replied.",
          rule: "",
          rule_name: "",
          current_step: 1,
          next_due: null,
          last_sent_at: null,
          campaign_version: 1,
        },
      ],
      held: [],
    });
    api.pauseCampaign.mockResolvedValue(detail);
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Open: Hospitals that run a DME" }));
    expect(await screen.findByText("Sent today")).toBeTruthy();
    expect(screen.getByText(/Drew Ellis/)).toBeTruthy();
    expect(screen.getByLabelText("Emails per day for the next 7 days")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Pause" }));
    await waitFor(() => expect(api.pauseCampaign).toHaveBeenCalledWith("t1", "c1"));
  });

  it("does not offer the start box to someone who cannot manage Sam", async () => {
    api.fetchCampaigns.mockResolvedValue([defaultCampaign]);
    show(false);
    expect(await screen.findByText("Default campaign")).toBeTruthy();
    expect(screen.queryByText("What do you want to do?")).toBeNull();
  });
});

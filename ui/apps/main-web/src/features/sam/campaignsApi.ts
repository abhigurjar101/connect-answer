import { apiCall } from "../../lib/api";

/** Calls to Sam's campaign routes (`/api/v1/tenants/{id}/sales-agent/campaigns/...`). */

export interface CampaignPolicy {
  new_per_day: number;
  total_per_day: number;
  send_days: number[];
  holidays: string[];
  start_on: string | null;
  end_on: string | null;
  org_limit: number;
  minimum_certainty: string;
}

export interface Campaign {
  id: string;
  name: string;
  purpose: "sales" | "partnership" | "recruiting" | "reengagement";
  audience_rule: string;
  state: "draft" | "approved" | "live" | "paused" | "completed";
  version: number;
  content_mode: string;
  policy: CampaignPolicy;
  closure_wait: number;
  closure_unit: string;
  second_approver_required: boolean;
  hold_reason: string;
  ai_written: boolean;
  apply_to: string;
  is_default: boolean;
  launched_at: string | null;
  counts: Record<string, number>;
  /** Follow-ups go as replies under the first email. */
  thread_follow_ups?: boolean;
  /** Sam's strategy behind an AI-assisted campaign, as JSON, or "". */
  strategy?: string;
  /** The mailbox it sends from: another mailbox's id, or "" for the main one. */
  mailbox?: string;
}

export interface CampaignStep {
  position: number;
  delay: number;
  unit: string;
  template_key: string;
  template_version: number;
  name: string;
  subject: string;
  body: string;
  signature: string;
  locked: boolean;
  valid_until: string | null;
  source_document: string;
  ai_written: boolean;
  placeholders: string[];
  merged_subject: string;
  merged_body: string;
  expired: boolean;
}

export interface CheckpointState {
  checkpoint: "audience" | "message" | "schedule";
  approved: boolean;
  approved_by: string | null;
  approved_at: string | null;
}

export interface HeldReason {
  reason: string;
  count: number;
}

export interface CampaignDetail {
  campaign: Campaign;
  steps: CampaignStep[];
  checkpoints: CheckpointState[];
  launch_gaps: string[];
  warnings: string[];
  held_reasons: HeldReason[];
  default_steps: { step: number; days_after: number; subject: string }[];
}

export interface SimulationDay {
  day: string;
  sending_day: boolean;
  first: number;
  follow_up: number;
  total: number;
}

export interface Timeline {
  enrolment_id: string;
  email: string;
  name: string;
  sends: { step: number; day: string }[];
  outcome: string;
  finished_on: string | null;
}

export interface Simulation {
  days: SimulationDay[];
  timelines: Timeline[];
  peak: number;
  peak_day: string | null;
  total: number;
  not_started: number;
  notes: string[];
}

export interface Enrolment {
  id: string;
  lead_id: string;
  email: string;
  name: string;
  company: string;
  state: string;
  reason: string;
  rule: string;
  rule_name: string;
  current_step: number;
  next_due: string | null;
  last_sent_at: string | null;
  campaign_version: number;
}

export interface CampaignToday {
  campaign: Campaign;
  sent_today: number;
  first_today: number;
  next_days: Simulation;
  replied: Enrolment[];
  held: Enrolment[];
}

export interface PlannedEmail {
  order: number;
  subject: string;
  body: string;
  signature: string;
  merged_subject: string;
  merged_body: string;
  placeholders: string[];
  unknown_placeholders: string[];
  dates: string[];
  valid_until: string | null;
  source_document: string;
}

export interface PlannedCampaign {
  name: string;
  purpose: string;
  group: string;
  audience_rule: string;
  contacts: number;
  eligible: number;
  held: number;
  held_reasons: HeldReason[];
  backups: number;
  emails: PlannedEmail[];
  needs_draft: boolean;
  hold_reason: string;
  warnings: string[];
  delay: number;
  delay_unit: string;
  /** From Sam's strategy: what this audience gets, in the Brain's words. */
  value?: string;
  /** How many emails Sam will draft for it. */
  steps?: number;
}

export interface Question {
  key: string;
  text: string;
  suggestion: string;
}

export interface IntakeResult {
  summary: string;
  questions: Question[];
  warnings: string[];
  files: { name: string; kind: string }[];
  campaigns: PlannedCampaign[];
  new_per_day: number;
  total_per_day: number;
  saved: boolean;
  campaign_ids: string[];
  leads_added: number;
  notes: string[];
  /** Sam's strategy as JSON, when it proposed one. Sent back as the answer
   *  `strategy` so the saved plan is the one shown. */
  strategy?: string;
}

export interface IntakeInput {
  files: { filename: string; content: string }[];
  text: string;
  goal: string;
  answers: Record<string, string>;
  save: boolean;
}

const base = (tenantId: string) => `/tenants/${tenantId}/sales-agent/campaigns`;

export const fetchCampaigns = (tenantId: string) =>
  apiCall<{ items: Campaign[] }>(base(tenantId)).then((found) => found.items);

export const fetchCampaign = (tenantId: string, campaignId: string) =>
  apiCall<CampaignDetail>(`${base(tenantId)}/${campaignId}`);

export const runIntake = (tenantId: string, body: IntakeInput) =>
  apiCall<IntakeResult>(`${base(tenantId)}/intake`, { method: "POST", body });

export const updateCampaign = (
  tenantId: string,
  campaignId: string,
  body: { thread_follow_ups?: boolean },
) => apiCall<CampaignDetail>(`${base(tenantId)}/${campaignId}`, { method: "PUT", body });

export const approveCheckpoint = (tenantId: string, campaignId: string, checkpoint: string) =>
  apiCall<CampaignDetail>(`${base(tenantId)}/${campaignId}/approve`, {
    method: "POST",
    body: { checkpoint },
  });

export const applyMergeFields = (tenantId: string, campaignId: string, position: number) =>
  apiCall<CampaignDetail>(`${base(tenantId)}/${campaignId}/merge-fields`, {
    method: "POST",
    body: { position },
  });

export const simulateCampaign = (
  tenantId: string,
  campaignId: string,
  days: number,
  replies: { enrolment_id: string; after_step: number }[] = [],
) =>
  apiCall<Simulation>(`${base(tenantId)}/${campaignId}/simulate`, {
    method: "POST",
    body: { days, replies },
  });

export const launchCampaign = (tenantId: string, campaignId: string) =>
  apiCall<CampaignDetail>(`${base(tenantId)}/${campaignId}/launch`, { method: "POST" });

export const pauseCampaign = (tenantId: string, campaignId: string) =>
  apiCall<CampaignDetail>(`${base(tenantId)}/${campaignId}/pause`, { method: "POST" });

export const resumeCampaign = (tenantId: string, campaignId: string) =>
  apiCall<CampaignDetail>(`${base(tenantId)}/${campaignId}/resume`, { method: "POST" });

export const fetchEnrolments = (tenantId: string, campaignId: string, state = "") =>
  apiCall<{ items: Enrolment[] }>(
    `${base(tenantId)}/${campaignId}/enrolments${state ? `?state=${encodeURIComponent(state)}` : ""}`,
  ).then((found) => found.items);

export const fetchCampaignToday = (tenantId: string, campaignId: string) =>
  apiCall<CampaignToday>(`${base(tenantId)}/${campaignId}/today`);

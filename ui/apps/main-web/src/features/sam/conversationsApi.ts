import { apiCall } from "../../lib/api";

/** Calls to Sam's conversation routes: what Sam made of each reply, "Replies needing you",
 *  how far Sam may act on each kind of reply, and a campaign's results. */

export interface ReplyReview {
  id: string;
  reply_id: string;
  lead_id: string;
  lead_email: string;
  lead_name: string;
  company: string;
  subject: string;
  snippet: string;
  received_at: string | null;
  kind: string;
  kind_label: string;
  /** 0 to 1. Below 0.7 the reply waits for a person whatever the level. */
  confidence: number;
  /** "ai", or "rules" when Sam's AI did not read it. */
  source: string;
  evidence: string[];
  summary: string;
  next_step: string;
  return_on: string | null;
  referral_name: string;
  referral_email: string;
  topics: string[];
  draft_subject: string;
  draft_body: string;
  level: "shadow" | "suggest" | "automatic";
  state: "shadow" | "waiting" | "needs_you" | "sent" | "done" | "dismissed";
  why: string;
  person_kind: string;
  agreed: boolean | null;
  campaign_id: string | null;
  created_at: string;
}

export interface AutonomyRow {
  kind: string;
  label: string;
  level: "shadow" | "suggest" | "automatic";
  level_label: string;
  highest: "suggest" | "automatic";
  compared: number;
  agreed: number;
  percent: number | null;
  basis: string;
  next_level: "suggest" | "automatic" | null;
  blocked: string;
}

export interface Autonomy {
  rows: AutonomyRow[];
  rule: string;
  never: string;
}

export interface StepResult {
  step: number;
  sent: number;
  replies: number;
  positive: number;
  booking_clicks: number;
  opens: number;
  reply_rate: number | null;
  positive_rate: number | null;
}

export interface CampaignReport {
  steps: StepResult[];
  sent: number;
  replies: number;
  positive: number;
  booking_clicks: number;
  opens: number;
  reply_rate: number | null;
  notes: string[];
  suggestions: string[];
}

const base = (tenantId: string) => `/tenants/${tenantId}/sales-agent`;

export const fetchReviews = (tenantId: string, open = false) =>
  apiCall<{ items: ReplyReview[]; kinds: Record<string, string> }>(
    `${base(tenantId)}/replies/reviews${open ? "?open=true" : ""}`,
  );

export const approveReview = (tenantId: string, reviewId: string, body?: string) =>
  apiCall<ReplyReview>(`${base(tenantId)}/replies/reviews/${reviewId}/approve`, {
    method: "POST",
    body: body === undefined ? {} : { body },
  });

export const dismissReview = (tenantId: string, reviewId: string, kind?: string) =>
  apiCall<ReplyReview>(`${base(tenantId)}/replies/reviews/${reviewId}/dismiss`, {
    method: "POST",
    body: kind ? { kind } : {},
  });

export const checkReview = (tenantId: string, reviewId: string, kind: string) =>
  apiCall<ReplyReview>(`${base(tenantId)}/replies/reviews/${reviewId}/check`, {
    method: "POST",
    body: { kind },
  });

export const fetchAutonomy = (tenantId: string) =>
  apiCall<Autonomy>(`${base(tenantId)}/replies/autonomy`);

export const setAutonomy = (tenantId: string, kind: string, level: string) =>
  apiCall<Autonomy>(`${base(tenantId)}/replies/autonomy/${kind}`, {
    method: "PUT",
    body: { level },
  });

export const fetchCampaignReport = (tenantId: string, campaignId: string) =>
  apiCall<CampaignReport>(`${base(tenantId)}/campaigns/${campaignId}/report`);

/** "92% sure" */
export function sure(confidence: number): string {
  return `${Math.round(confidence * 100)}% sure`;
}

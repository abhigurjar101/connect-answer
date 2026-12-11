import { BFF_CSRF_HEADER } from "@connect/auth-core";

import { apiCall } from "../../lib/api";
import { env } from "../../lib/env";
import type { Mailbox, MicrosoftConnect } from "./api";

/** Calls for Sam at scale: several mailboxes, deliverability, booking events, experiments,
 *  and the Clients switcher and agency overview (which go to the BFF itself). */

const base = (tenantId: string) => `/tenants/${tenantId}/sales-agent`;

// Mailboxes

export interface MailboxItem {
  /** Empty for the main mailbox. */
  id: string;
  label: string;
  from_name: string;
  signature: string;
  daily_cap: number;
  is_default: boolean;
  connection: Mailbox;
  /** Campaigns (not finished) that send from it. */
  campaigns: string[];
}

export interface MailboxDetails {
  label: string;
  from_name: string;
  signature: string;
  daily_cap: number;
}

export const fetchMailboxes = (tenantId: string) =>
  apiCall<{ items: MailboxItem[] }>(`${base(tenantId)}/mailboxes`);

export const addMailbox = (tenantId: string, body: MailboxDetails) =>
  apiCall<MailboxItem>(`${base(tenantId)}/mailboxes`, { method: "POST", body });

export const updateMailbox = (tenantId: string, id: string, body: MailboxDetails) =>
  apiCall<MailboxItem>(`${base(tenantId)}/mailboxes/${id}`, { method: "PUT", body });

export const removeMailbox = (tenantId: string, id: string) =>
  apiCall<{ items: MailboxItem[] }>(`${base(tenantId)}/mailboxes/${id}`, { method: "DELETE" });

export const saveExtraGoogle = (
  tenantId: string,
  id: string,
  body: { client_id: string; client_secret: string },
) => apiCall<Mailbox>(`${base(tenantId)}/mailboxes/${id}/app`, { method: "PUT", body });

export const connectExtraGoogle = (tenantId: string, id: string) =>
  apiCall<{ url: string }>(`${base(tenantId)}/mailboxes/${id}/connect`, { method: "POST" });

export const connectExtraMicrosoft = (tenantId: string, id: string, body: MicrosoftConnect) =>
  apiCall<{ url: string }>(`${base(tenantId)}/mailboxes/${id}/microsoft/connect`, {
    method: "POST",
    body,
  });

export const checkExtraShared = (tenantId: string, id: string) =>
  apiCall<Mailbox>(`${base(tenantId)}/mailboxes/${id}/microsoft/check`, { method: "POST" });

export const disconnectExtra = (tenantId: string, id: string) =>
  apiCall<Mailbox>(`${base(tenantId)}/mailboxes/${id}/connection`, { method: "DELETE" });

export const setCampaignMailbox = (tenantId: string, campaignId: string, mailboxId: string) =>
  apiCall<{ campaign_id: string; mailbox_id: string }>(
    `${base(tenantId)}/campaigns/${campaignId}/mailbox`,
    { method: "PUT", body: { mailbox_id: mailboxId || null } },
  );

// Deliverability

export interface DomainCheck {
  name: "SPF" | "DKIM" | "DMARC";
  state: "ok" | "missing" | "unknown";
  fix: string;
}

export interface MailboxRates {
  days: number;
  sends: number;
  bounces: number;
  complaints: number;
  unsubscribes: number;
  bounce_rate: number | null;
  complaint_rate: number | null;
  unsubscribe_rate: number | null;
}

export interface Forecast {
  days: number;
  daily_cap: number;
  needed: { day: string; needed: number }[];
  over_days: number;
  peak: number;
  peak_day: string | null;
  warning: string;
}

export interface MailboxHealth {
  key: string;
  label: string;
  address: string;
  domain: string;
  connected: boolean;
  checks: DomainCheck[];
  rates: MailboxRates[];
  paused: boolean;
  pause_reason: string;
  paused_at: string | null;
  fix: string;
  warning: string;
  forecast: Forecast | null;
}

export interface SendingRules {
  bounce_rate: number;
  min_sends: number;
  complaint_rate: number;
  experiment_min_sends: number;
}

export interface Deliverability {
  mailboxes: MailboxHealth[];
  rules: SendingRules;
}

export const fetchDeliverability = (tenantId: string) =>
  apiCall<Deliverability>(`${base(tenantId)}/deliverability`);

export const clearMailboxPause = (tenantId: string, key: string) =>
  apiCall<Deliverability>(`${base(tenantId)}/deliverability/${key}/clear`, { method: "POST" });

export const saveSendingRules = (tenantId: string, body: SendingRules) =>
  apiCall<SendingRules>(`${base(tenantId)}/sending-rules`, { method: "PUT", body });

// Booking events

export interface BookingHook {
  url: string;
  configured: boolean;
  rotated_at: string | null;
  available: boolean;
  signature_header: string;
  /** Only right after it was made. */
  secret: string;
}

export const fetchBookingHook = (tenantId: string) =>
  apiCall<BookingHook>(`${base(tenantId)}/booking-webhook`);

export const rotateBookingSecret = (tenantId: string) =>
  apiCall<BookingHook>(`${base(tenantId)}/booking-webhook/secret`, { method: "POST" });

export const markMeetingBooked = (tenantId: string, leadId: string) =>
  apiCall<{ lead_id: string; booked: boolean }>(`${base(tenantId)}/leads/${leadId}/meeting`, {
    method: "POST",
    body: {},
  });

// Experiments

export interface ArmResult {
  arm: "A" | "B";
  sends: number;
  replies: number;
  positive: number;
  meetings: number;
  reply_rate: number | null;
}

export interface Experiment {
  position: number;
  kind: "subject" | "opening";
  variant_subject: string;
  variant_body: string;
  a: ArmResult;
  b: ArmResult;
  ready: boolean;
  note: string;
}

export interface Experiments {
  items: Experiment[];
  min_sends: number;
}

const experimentsOf = (tenantId: string, campaignId: string) =>
  `${base(tenantId)}/campaigns/${campaignId}`;

export const fetchExperiments = (tenantId: string, campaignId: string) =>
  apiCall<Experiments>(`${experimentsOf(tenantId, campaignId)}/experiments`);

export const addVariant = (
  tenantId: string,
  campaignId: string,
  position: number,
  body: { kind: "subject" | "opening"; text: string },
) =>
  apiCall<Experiments>(`${experimentsOf(tenantId, campaignId)}/steps/${position}/variant`, {
    method: "POST",
    body,
  });

export const removeVariant = (tenantId: string, campaignId: string, position: number) =>
  apiCall<Experiments>(`${experimentsOf(tenantId, campaignId)}/steps/${position}/variant`, {
    method: "DELETE",
  });

export const chooseVariant = (
  tenantId: string,
  campaignId: string,
  position: number,
  keep: "A" | "B",
) =>
  apiCall<Experiments>(`${experimentsOf(tenantId, campaignId)}/steps/${position}/variant/choose`, {
    method: "POST",
    body: { keep },
  });

// The Clients switcher and the agency overview (the BFF's own routes)

export interface HeldOrganization {
  name: string;
  code: string;
  active: boolean;
}

export interface AgencySummary {
  hired: boolean;
  live_campaigns: number;
  sends_today: number;
  needs_person: number;
  paused_by_deliverability: number;
  test_mode: boolean;
}

export interface AgencyLine extends HeldOrganization {
  /** Null when that organization could not be read just now. */
  summary: AgencySummary | null;
}

async function bffJson<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`${env.bffUrl}${path}`, {
    credentials: "include",
    ...init,
    headers: { accept: "application/json", ...(init.headers ?? {}) },
  });
  if (!response.ok) throw new Error(`The sign-in service answered ${response.status}.`);
  return (await response.json()) as T;
}

export const fetchHeldOrganizations = () =>
  bffJson<{ items: HeldOrganization[] }>("/bff/organizations");

export const fetchAgency = () => bffJson<{ items: AgencyLine[] }>("/bff/agency");

export const switchOrganization = (code: string) =>
  bffJson<{ switched: boolean }>("/bff/switch", {
    method: "POST",
    headers: { "content-type": "application/json", ...BFF_CSRF_HEADER },
    body: JSON.stringify({ code }),
  });

/** Sign in to one more client: that organization's own sign-in, kept beside this one. */
export const addOrganizationUrl = (returnTo: string) =>
  `${env.bffUrl}/bff/login?add=1&return_to=${encodeURIComponent(returnTo)}`;

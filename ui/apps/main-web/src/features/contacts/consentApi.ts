import type { PermissionCode } from "@connect/permissions";

import { guarded, NoAccessError } from "../../lib/access";
import { apiCall, ApiError } from "../../lib/api";
import { dateText } from "../records/format";

/**
 * Contact permission: a contact's consent history, recording and revoking a consent, the
 * answer "may we contact this person on this channel for this purpose, and why", and the
 * organization's "outbound to people who did not ask". The types follow
 * `contacts/api/consent_routes.py`.
 */

const base = (tenantId: string) => `/tenants/${tenantId}/contacts`;

export const CHANNELS = [
  { value: "text", label: "Text" },
  { value: "email", label: "Email" },
  { value: "voice", label: "Phone call" },
] as const;

export const PURPOSES = [
  { value: "care_coordination", label: "Care coordination" },
  { value: "order_updates", label: "Order updates" },
  { value: "marketing", label: "Marketing" },
  { value: "acquisition", label: "Acquisition (becoming a customer)" },
] as const;

export const SOURCES = [
  { value: "web_form", label: "Web form" },
  { value: "meta_lead_form", label: "Meta lead form" },
  { value: "phone", label: "Phone" },
  { value: "paper", label: "Paper" },
  { value: "portal", label: "Patient portal" },
  { value: "import", label: "Import" },
  { value: "staff", label: "Recorded by staff" },
] as const;

const OTHER_SOURCES: Record<string, string> = { text_reply: "Text reply" };

export const REVOKE_HOW = [
  { value: "phone", label: "Phone" },
  { value: "email", label: "Email" },
  { value: "paper", label: "Paper" },
  { value: "portal", label: "Patient portal" },
  { value: "staff", label: "Staff" },
] as const;

const HOW_LABEL: Record<string, string> = { text_reply: "Text reply (STOP)", ...Object.fromEntries(REVOKE_HOW.map((one) => [one.value, one.label])) };

export const channelLabel = (value: string) => CHANNELS.find((one) => one.value === value)?.label ?? value;
export const purposeLabel = (value: string) => (value === "all" ? "Every purpose" : (PURPOSES.find((one) => one.value === value)?.label ?? value));
export const sourceLabel = (value: string) => SOURCES.find((one) => one.value === value)?.label ?? OTHER_SOURCES[value] ?? value;
export const howLabel = (value: string) => HOW_LABEL[value] ?? value;

export interface ConsentEvent {
  id: string;
  contact_id: string;
  channel: string;
  purpose: string;
  action: "given" | "revoked";
  source: string;
  given_at: string;
  recorded_at: string;
  recorded_by: string | null;
  wording_text: string;
  wording_version: string;
  evidence_document_id: string | null;
  evidence_recording_ref: string;
  organization: string;
  address: string;
  ai_disclosure: boolean;
  recording_consent: boolean;
  note: string;
  module: string;
  revoked_at: string | null;
  revoked_how: string;
  revoked_by: string | null;
  active: boolean;
}

/** The status of a consent in the history: in force, revoked (when and how), or a withdrawal. */
export function consentStatus(event: ConsentEvent): string {
  if (event.action === "revoked") return "Withdrawal";
  if (event.revoked_at) return `Revoked ${dateText(event.revoked_at)} by ${howLabel(event.revoked_how).toLowerCase()}`;
  return "In force";
}

/** The call terms of a consent to calls: AI voice and recording. */
export function callTerms(event: ConsentEvent): string {
  if (event.channel !== "voice" || event.action !== "given") return "";
  return [event.ai_disclosure ? "AI voice agreed" : "No AI voice", event.recording_consent ? "recording agreed" : "no recording"].join(", ");
}

export interface NewConsentEvent {
  channel: string;
  purpose: string;
  action?: "given" | "revoked";
  source: string;
  given_at: string;
  wording_text?: string;
  wording_version?: string;
  evidence_document_id?: string | null;
  evidence_recording_ref?: string;
  organization?: string;
  address?: string;
  ai_disclosure?: boolean;
  recording_consent?: boolean;
  note?: string;
}

export interface ContactVerdict {
  channel: string;
  purpose: string;
  allowed: boolean;
  rule: string;
  reason: string;
  consent_event_id: string | null;
  ai_disclosure: boolean;
  recording_consent: boolean;
}

export interface OutboundSetting {
  unasked_outbound: boolean;
  confirmed_by: string | null;
  confirmed_by_email: string;
  confirmed_at: string | null;
  wording_version: string;
  updated_at: string | null;
  current_wording: string;
  current_wording_version: string;
}

const OUTBOUND = "contacts.outbound.change";

/** The outbound permission may be newer than the generated catalog: a refusal still names it. */
async function outboundGuard<T>(what: string, call: () => Promise<T>): Promise<T> {
  try {
    return await call();
  } catch (caught: unknown) {
    if (caught instanceof ApiError && caught.status === 403 && caught.code === "permission_denied") {
      throw new NoAccessError(OUTBOUND as PermissionCode, what, caught.correlationId, "Switching on outbound contact to people who did not ask");
    }
    throw caught;
  }
}

export const fetchConsentEvents = (tenantId: string, contactId: string) =>
  guarded("contacts.see", "the consent history", () => apiCall<{ events: ConsentEvent[] }>(`${base(tenantId)}/${contactId}/consent-events`)).then(
    (found) => found.events,
  );

export const recordConsentEvent = (tenantId: string, contactId: string, body: NewConsentEvent) =>
  guarded("contacts.change", "recording consent", () => apiCall<ConsentEvent>(`${base(tenantId)}/${contactId}/consent-events`, { method: "POST", body }));

export const revokeConsentEvent = (tenantId: string, contactId: string, eventId: string, how: string) =>
  guarded("contacts.change", "revoking consent", () =>
    apiCall<ConsentEvent>(`${base(tenantId)}/${contactId}/consent-events/${eventId}/revoke`, { method: "POST", body: { how } }),
  );

export const fetchContactPermission = (tenantId: string, contactId: string) =>
  guarded("contacts.see", "who may be contacted", () => apiCall<{ verdicts: ContactVerdict[] }>(`${base(tenantId)}/${contactId}/contact-permission`)).then(
    (found) => found.verdicts,
  );

export const fetchOutboundSetting = (tenantId: string) =>
  guarded("contacts.see", "the outbound setting", () => apiCall<OutboundSetting>(`${base(tenantId)}/outbound-setting`));

export const saveOutboundSetting = (tenantId: string, body: { unasked_outbound: boolean; legal_review_confirmed: boolean; wording_version: string }) =>
  outboundGuard("switching outbound contact to people who did not ask", () =>
    apiCall<OutboundSetting>(`${base(tenantId)}/outbound-setting`, { method: "PUT", body }),
  );

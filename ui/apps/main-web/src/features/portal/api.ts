import { ApiError } from "@connect/api-client";

import { apiCall } from "../../lib/api";
import { env } from "../../lib/env";

/**
 * The patient portal. Patients are not staff: they sign in with their date of birth and a
 * code sent by text or email, and the BFF keeps their session in an HttpOnly cookie of its
 * own. Page code never holds a token. Staff routes are under `/tenants/{id}/portal`.
 */

const door = (tenantId: string) => `/public/portal/${tenantId}`;

export interface PortalDoor {
  organization: string;
  phone: string;
  /** The organization's colour, or empty for ours; with the text colour that reads on it. */
  accent_color?: string;
  accent_ink?: string;
  welcome?: string;
  /** The CAPTCHA to show: `fake` on a developer's machine, empty when none is set up. */
  captcha: string;
  captcha_key: string;
}

export interface PortalStarted {
  challenge_id: string;
  sent_to: string;
  resend_after_seconds: number;
  message: string;
  /** Only on a developer's machine with sending held: the code, shown on the page. */
  local_code: string;
}

export interface PortalPatient {
  contact_id: string;
  name: string;
}

export interface PortalSession {
  patients: PortalPatient[];
  contact_id: string | null;
  expires_at: string;
  idle_minutes: number;
}

export interface PortalHome {
  open_orders: number;
  documents: number;
  to_sign: number;
  open_requests: number;
  balance_cents: number;
}

export interface PortalOrder {
  id: string;
  number: string;
  status: string;
  status_label: string;
  created_on: string;
  items: { code: string; quantity: number; name: string }[];
  delivery: string;
  delivery_status: string;
  delivery_on: string | null;
  tracking: string;
}

export interface PortalDocument {
  id: string;
  title: string;
  kind: string;
  received_at: string;
  content_type: string;
  order_number: string;
}

export interface PortalForm {
  id: string;
  order_id: string;
  order_number: string;
  title: string;
  document_id: string;
  printed_at: string;
}

export interface PortalBills {
  balance_cents: number;
  currency: string;
  invoices: {
    id: string;
    number: string;
    issued_on: string;
    due_on: string | null;
    amount_cents: number;
    open_cents: number;
    status: string;
  }[];
  pay_links: { id: string; amount_cents: number; description: string; url: string; created_at: string }[];
  can_pay: boolean;
  /** The least the patient may choose to pay. */
  pay_minimum_cents: number;
  /** An online payment fee on top: a fixed amount plus hundredths of a percent. */
  pay_fee_cents: number;
  pay_fee_basis_points: number;
}

/** The online payment fee on a payment of this amount, as the server works it out. */
export function onlineFee(bills: Pick<PortalBills, "pay_fee_cents" | "pay_fee_basis_points">, amountCents: number): number {
  return bills.pay_fee_cents + Math.floor((amountCents * bills.pay_fee_basis_points + 5000) / 10000);
}

export interface PortalDetails {
  first_name: string;
  last_name: string;
  mobile: string;
  phone: string;
  email: string;
  address: string;
  address2: string;
  city: string;
  state: string;
  zip: string;
}

export interface PortalPolicy {
  payer_name: string;
  rank: string;
  member_id_end: string;
  active: boolean;
  starts_on: string | null;
  ends_on: string | null;
}

export interface AskedField {
  name: string;
  label: string;
  value: string;
}

export interface PortalAsked {
  id: string;
  kind: "details" | "insurance";
  kind_label: string;
  status: "pending" | "approved" | "declined" | "withdrawn";
  status_label: string;
  created_at: string;
  decided_at: string | null;
  reason: string;
  fields: AskedField[];
}

export type RequestKind = PortalAsked["kind"];

/* ---------- the patient ---------- */

export const fetchDoor = (tenantId: string) => apiCall<PortalDoor>(door(tenantId));

export const startSignIn = (
  tenantId: string,
  body: { kind: "text" | "email"; address: string; dob: string; captcha: string },
) => apiCall<PortalStarted>(`${door(tenantId)}/sign-in`, { method: "POST", body });

export const startFromInvite = (tenantId: string, body: { token: string; dob: string; captcha: string }) =>
  apiCall<PortalStarted>(`${door(tenantId)}/sign-in/invite`, { method: "POST", body });

export const resendCode = (tenantId: string, challengeId: string, address: string) =>
  apiCall<PortalStarted>(`${door(tenantId)}/sign-in/${challengeId}/resend`, { method: "POST", body: { address } });

export const verifyCode = (tenantId: string, challengeId: string, code: string) =>
  apiCall<PortalSession>(`${door(tenantId)}/sign-in/${challengeId}/verify`, { method: "POST", body: { code } });

export const fetchSession = (tenantId: string) => apiCall<PortalSession>(`${door(tenantId)}/session`);

export const choosePatient = (tenantId: string, contactId: string) =>
  apiCall<PortalSession>(`${door(tenantId)}/session/patient`, { method: "POST", body: { contact_id: contactId } });

export const signOut = (tenantId: string) => apiCall<unknown>(`${door(tenantId)}/sign-out`, { method: "POST" });

export const checkInvite = (tenantId: string, token: string) =>
  apiCall<{ state: string; message: string }>(`/public/links/${tenantId}/check`, {
    method: "POST",
    body: { token, purpose: "portal.invite" },
  });

export const fetchHome = (tenantId: string) => apiCall<PortalHome>(`${door(tenantId)}/home`);
export const fetchOrders = (tenantId: string) => apiCall<PortalOrder[]>(`${door(tenantId)}/orders`);
export const fetchDocuments = (tenantId: string) => apiCall<PortalDocument[]>(`${door(tenantId)}/documents`);
export const fetchForms = (tenantId: string) => apiCall<PortalForm[]>(`${door(tenantId)}/forms`);

/** The file's address through the BFF; the browser sends the portal cookie with it. */
export const documentUrl = (tenantId: string, documentId: string) =>
  `${env.bffUrl}/bff/api/public/portal/${tenantId}/documents/${documentId}/file`;

export const signForm = (
  tenantId: string,
  form: PortalForm,
  body: { name: string; relation: string; agreed: boolean; drawing?: string },
) => apiCall<unknown>(`${door(tenantId)}/forms/${form.order_id}/${form.id}/sign`, { method: "POST", body });

export const fetchBills = (tenantId: string) => apiCall<PortalBills>(`${door(tenantId)}/bills`);

export const payBalance = (tenantId: string, returnUrl: string, amountCents?: number) =>
  apiCall<{ url: string }>(`${door(tenantId)}/bills/pay`, {
    method: "POST",
    body: { return_url: returnUrl, ...(amountCents ? { amount_cents: amountCents } : {}) },
  });

export interface PortalOffice {
  name: string;
  line1: string;
  line2: string;
  city: string;
  state: string;
  zip: string;
  phone: string;
  /** Miles as the crow flies from the ZIP code; null when unknown. */
  miles: number | null;
}

export const fetchOffices = (tenantId: string, zip: string) =>
  apiCall<{ zip: string; offices: PortalOffice[] }>(`${door(tenantId)}/offices${zip ? `?zip=${encodeURIComponent(zip)}` : ""}`);

export const addCardPhoto = (tenantId: string, requestId: string, body: { side: "front" | "back"; content_type: string; data: string }) =>
  apiCall<PortalAsked>(`${door(tenantId)}/requests/${requestId}/card`, { method: "POST", body });

export const fetchDetails = (tenantId: string) => apiCall<PortalDetails>(`${door(tenantId)}/details`);
export const fetchInsurance = (tenantId: string) => apiCall<PortalPolicy[]>(`${door(tenantId)}/insurance`);
export const fetchAsked = (tenantId: string) => apiCall<PortalAsked[]>(`${door(tenantId)}/requests`);

export const askForChange = (tenantId: string, kind: RequestKind, values: Record<string, string>) =>
  apiCall<PortalAsked>(`${door(tenantId)}/requests`, { method: "POST", body: { kind, values } });

export const withdrawAsked = (tenantId: string, id: string) =>
  apiCall<unknown>(`${door(tenantId)}/requests/${id}/withdraw`, { method: "POST" });

/* ---------- staff ---------- */

const staff = (tenantId: string) => `/tenants/${tenantId}/portal`;

export interface PortalLink {
  id: string;
  purpose: string;
  created_at: string;
  expires_at: string;
  state: string;
  state_label: string;
  opened_at: string | null;
  open_count: number;
  used_at: string | null;
  withdrawn_at: string | null;
  created_by: string | null;
}

export interface StaffRequest extends Omit<PortalAsked, "kind" | "status"> {
  kind: RequestKind;
  status: PortalAsked["status"];
  contact_id: string;
  decided_by: string | null;
  work_item_id: string | null;
}

export interface PortalContact {
  enabled: boolean;
  /** No choice made for this patient: the organization's setting decides. */
  by_settings: boolean;
  changed_at: string | null;
  changed_by: string | null;
  last_sign_in_at: string | null;
  can_text: boolean;
  can_email: boolean;
  links: PortalLink[];
  requests: StaffRequest[];
}

export interface PortalPaySettings {
  pay_minimum_cents: number;
  pay_fee_cents: number;
  pay_fee_basis_points: number;
}

export const savePortalPaySettings = (tenantId: string, body: { minimum_cents: number; fee_cents: number; fee_basis_points: number }) =>
  apiCall<PortalSettings>(`/tenants/${tenantId}/portal/settings/pay`, { method: "PUT", body });

export interface PortalSettings extends PortalPaySettings {
  everyone: boolean;
  document_kinds: string[];
  known_kinds: { code: string; label: string }[];
  updated_at: string | null;
  updated_by: string | null;
}

export const fetchPortalContact = (tenantId: string, contactId: string) =>
  apiCall<PortalContact>(`${staff(tenantId)}/contacts/${contactId}`);

export const setPortalAccess = (tenantId: string, contactId: string, enabled: boolean) =>
  apiCall<unknown>(`${staff(tenantId)}/contacts/${contactId}/access`, { method: "PUT", body: { enabled } });

export const invitePatient = (tenantId: string, contactId: string, channel: "text" | "email", days: number) =>
  apiCall<PortalLink>(`${staff(tenantId)}/contacts/${contactId}/invite`, { method: "POST", body: { channel, days } });

export const withdrawLink = (tenantId: string, linkId: string) =>
  apiCall<unknown>(`${staff(tenantId)}/links/${linkId}/withdraw`, { method: "POST" });

export const fetchRequests = (tenantId: string, query: { status?: string; offset?: number; limit?: number }) => {
  const params = new URLSearchParams();
  if (query.status) params.set("status", query.status);
  if (query.offset) params.set("offset", String(query.offset));
  params.set("limit", String(query.limit ?? 50));
  return apiCall<{ items: StaffRequest[]; total: number }>(`${staff(tenantId)}/requests?${params.toString()}`);
};

export const fetchRequest = (tenantId: string, id: string) =>
  apiCall<{ request: StaffRequest; on_file: PortalDetails }>(`${staff(tenantId)}/requests/${id}`);

export const decideRequest = (tenantId: string, id: string, approve: boolean, reason: string) =>
  apiCall<StaffRequest>(`${staff(tenantId)}/requests/${id}/decision`, { method: "POST", body: { approve, reason } });

export const fetchPortalSettings = (tenantId: string) => apiCall<PortalSettings>(`${staff(tenantId)}/settings`);

export const savePortalSettings = (tenantId: string, everyone: boolean, documentKinds: string[]) =>
  apiCall<PortalSettings>(`${staff(tenantId)}/settings`, {
    method: "PUT",
    body: { everyone, document_kinds: documentKinds },
  });

/** The session ended (timed out, signed out elsewhere, or access was switched off). */
export function isEnded(caught: unknown): boolean {
  return caught instanceof ApiError && caught.status === 401;
}

/** Money as dollars: 12345 → "$123.45". */
export function money(cents: number): string {
  return (cents / 100).toLocaleString("en-US", { style: "currency", currency: "USD" });
}

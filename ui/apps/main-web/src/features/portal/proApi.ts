import { apiCall } from "../../lib/api";
import { env } from "../../lib/env";

/**
 * The doctor and facility portal. Doctors, and people at a facility or lab, are not staff:
 * they sign in with a code sent to the phone or email the office has for them, and the BFF
 * keeps their session in an HttpOnly cookie of its own. Signing papers needs their PIN.
 * Staff routes are under `/tenants/{id}/portal/pros`.
 */

const door = (tenantId: string) => `/public/pro/${tenantId}`;
const staff = (tenantId: string) => `/tenants/${tenantId}/portal/pros`;

export interface ProDoor {
  organization: string;
  phone: string;
  captcha: string;
  captcha_key: string;
}

export interface ProStarted {
  challenge_id: string;
  sent_to: string;
  resend_after_seconds: number;
  message: string;
  local_code: string;
}

export interface ProSession {
  member_id: string;
  kind: "doctor" | "facility";
  kind_label: string;
  name: string;
  organization_name: string;
  npi: string;
  has_pin: boolean;
  expires_at: string;
  idle_minutes: number;
  organizations_index: boolean;
}

export interface ProHome {
  to_sign: number;
  signed_recently: number;
  open_orders: number;
  patients: number;
  shared_orders: number;
  documents: number;
}

export interface ProItem {
  code: string;
  name: string;
  quantity: number;
}

export interface ProOrder {
  id: string;
  number: string;
  status: string;
  status_label: string;
  created_on: string;
  contact_id: string;
  patient_name: string;
  patient_dob: string;
  order_type: string;
  items: ProItem[];
}

export interface ProPaper {
  id: string;
  order_id: string;
  order_number: string;
  kind: string;
  kind_label: string;
  state: string;
  state_label: string;
  contact_id: string;
  patient_name: string;
  patient_dob: string;
  signed_on: string | null;
  valid_until: string | null;
}

export interface ProToSign {
  id: string;
  status: string;
  status_label: string;
  sent_at: string;
  note: string;
  decided_at: string | null;
  reason: string;
  paper: ProPaper | null;
}

export interface ProDocument {
  id: string;
  title: string;
  kind: string;
  received_at: string;
  content_type: string;
  order_number: string;
}

export interface ProPatient {
  contact_id: string;
  name: string;
  dob: string;
  phone: string;
  city: string;
  state: string;
}

export interface ProCompliance {
  device_id: string;
  contact_id: string;
  order_id: string;
  item_code: string;
  item_name: string;
  setup_on: string;
  status: string;
  status_label: string;
  days_met: number;
  days_required: number;
  window_end: string | null;
  patient_name: string;
}

export interface ProField {
  name: string;
  label: string;
  value: string;
}

export interface ProProfileRequest {
  id: string;
  member_id: string;
  doctor_id: string;
  status: string;
  created_at: string;
  decided_at: string | null;
  reason: string;
  fields: ProField[];
}

export interface ProProfile {
  name: string;
  npi: string;
  fields: ProField[];
  requests: ProProfileRequest[];
}

export interface ProShared {
  share_id: string;
  shared_at: string;
  note: string;
  order: ProOrder;
}

export type SignState = "waiting" | "signed" | "declined" | "withdrawn";

/* ---------- the portal itself ---------- */

export const fetchProDoor = (tenantId: string) => apiCall<ProDoor>(door(tenantId));
export const startProSignIn = (tenantId: string, body: { kind: "text" | "email"; address: string; captcha: string }) =>
  apiCall<ProStarted>(`${door(tenantId)}/sign-in`, { method: "POST", body });
export const startProInvite = (tenantId: string, body: { token: string; captcha: string }) =>
  apiCall<ProStarted>(`${door(tenantId)}/sign-in/invite`, { method: "POST", body });
export const resendProCode = (tenantId: string, challengeId: string, address: string) =>
  apiCall<ProStarted>(`${door(tenantId)}/sign-in/${challengeId}/resend`, { method: "POST", body: { address } });
export const verifyProCode = (tenantId: string, challengeId: string, code: string) =>
  apiCall<unknown>(`${door(tenantId)}/sign-in/${challengeId}/verify`, { method: "POST", body: { code } });
export const fetchProSession = (tenantId: string) => apiCall<ProSession>(`${door(tenantId)}/session`);
export const proSignOut = (tenantId: string) => apiCall<unknown>(`${door(tenantId)}/sign-out`, { method: "POST" });
export const fetchProOrganizations = (tenantId: string) =>
  apiCall<{ tenant_id: string; name: string }[]>(`${door(tenantId)}/organizations`);

export const setProPin = (tenantId: string, pin: string) => apiCall<unknown>(`${door(tenantId)}/pin`, { method: "POST", body: { pin } });
export const startProPinReset = (tenantId: string, channel: "text" | "email") =>
  apiCall<ProStarted>(`${door(tenantId)}/pin/reset`, { method: "POST", body: { channel } });
export const resetProPin = (tenantId: string, challengeId: string, code: string, pin: string) =>
  apiCall<unknown>(`${door(tenantId)}/pin/reset/${challengeId}`, { method: "POST", body: { code, pin } });

export const fetchProHome = (tenantId: string) => apiCall<ProHome>(`${door(tenantId)}/home`);
export const fetchProPapers = (tenantId: string, status: SignState) =>
  apiCall<ProToSign[]>(`${door(tenantId)}/papers?status=${status}`);
export const proPaperUrl = (tenantId: string, requestId: string) => `${env.bffUrl}/bff/api${door(tenantId)}/papers/${requestId}/file`;
export const signProPapers = (tenantId: string, requestIds: string[], pin: string) =>
  apiCall<{ signed: string[] }>(`${door(tenantId)}/papers/sign`, {
    method: "POST",
    body: { request_ids: requestIds, pin, agreed: true },
  });
export const declineProPaper = (tenantId: string, requestId: string, reason: string) =>
  apiCall<ProToSign>(`${door(tenantId)}/papers/${requestId}/decline`, { method: "POST", body: { reason } });
export const fetchProOrders = (tenantId: string, state: "open" | "closed" | "all") =>
  apiCall<ProOrder[]>(`${door(tenantId)}/orders?state=${state}`);
export const fetchProPatients = (tenantId: string, q: string) =>
  apiCall<ProPatient[]>(`${door(tenantId)}/patients?q=${encodeURIComponent(q)}`);
export const fetchProPatient = (tenantId: string, contactId: string) =>
  apiCall<{ patient: ProPatient; orders: ProOrder[]; papers: ProPaper[]; compliance: ProCompliance[] }>(
    `${door(tenantId)}/patients/${contactId}`,
  );
export const fetchProCompliance = (tenantId: string) => apiCall<ProCompliance[]>(`${door(tenantId)}/compliance`);
export const fetchProDocuments = (tenantId: string) => apiCall<ProDocument[]>(`${door(tenantId)}/documents`);
export const proDocumentUrl = (tenantId: string, documentId: string) =>
  `${env.bffUrl}/bff/api${door(tenantId)}/documents/${documentId}/file`;
export const fetchProProfile = (tenantId: string) => apiCall<ProProfile>(`${door(tenantId)}/profile`);
export const askProProfile = (tenantId: string, values: Record<string, string>) =>
  apiCall<ProProfileRequest>(`${door(tenantId)}/profile/requests`, { method: "POST", body: { values } });

export const fetchProShared = (tenantId: string) => apiCall<ProShared[]>(`${door(tenantId)}/shared`);
export const fetchProSharedDocuments = (tenantId: string, orderId: string) =>
  apiCall<ProDocument[]>(`${door(tenantId)}/shared/${orderId}/documents`);
export const proSharedZipUrl = (tenantId: string, orderId: string) => `${env.bffUrl}/bff/api${door(tenantId)}/shared/${orderId}/zip`;
export const sendProResult = (tenantId: string, orderId: string, body: { title: string; content_type: string; data: string }) =>
  apiCall<{ document_id: string }>(`${door(tenantId)}/shared/${orderId}/results`, { method: "POST", body });

/* ---------- staff ---------- */

export interface ProMember {
  id: string;
  kind: "doctor" | "facility";
  kind_label: string;
  directory_id: string;
  directory_name: string;
  name: string;
  email: string;
  mobile: string;
  npi: string;
  enabled: boolean;
  has_pin: boolean;
  pin_locked_until: string | null;
  last_sign_in_at: string | null;
  created_at: string;
}

export interface ProSignRequest {
  id: string;
  doctor_id: string;
  order_id: string;
  paper_id: string;
  document_id: string;
  status: string;
  status_label: string;
  sent_at: string;
  note: string;
  decided_at: string | null;
  reason: string;
  signed_document_id: string | null;
  paper: ProPaper | null;
}

export interface ProShare {
  id: string;
  place_id: string;
  place_name: string;
  order_id: string;
  shared_at: string;
  note: string;
  order: ProOrder | null;
}

export interface ProSettings {
  doctor_document_kinds: string[];
  facility_document_kinds: string[];
  result_kind: string;
  updated_at: string | null;
}

export const fetchProMembers = (tenantId: string, kind?: string) =>
  apiCall<{ members: ProMember[]; total: number; organizations_index: boolean }>(
    `${staff(tenantId)}/members?limit=200${kind ? `&kind=${kind}` : ""}`,
  );
export const addProMember = (
  tenantId: string,
  body: { kind: "doctor" | "facility"; directory_id: string; name: string; email: string; mobile: string },
) => apiCall<ProMember>(`${staff(tenantId)}/members`, { method: "POST", body });
export const changeProMember = (
  tenantId: string,
  memberId: string,
  body: { name: string; email: string; mobile: string; enabled: boolean },
) => apiCall<ProMember>(`${staff(tenantId)}/members/${memberId}`, { method: "PUT", body });
export const clearProPin = (tenantId: string, memberId: string) =>
  apiCall<ProMember>(`${staff(tenantId)}/members/${memberId}/clear-pin`, { method: "POST" });
export const inviteProMember = (tenantId: string, memberId: string, channel: "text" | "email") =>
  apiCall<unknown>(`${staff(tenantId)}/members/${memberId}/invite`, { method: "POST", body: { channel } });
export const fetchProOrderPapers = (tenantId: string, number: string) =>
  apiCall<{ order: ProOrder; papers: ProPaper[]; documents: ProDocument[]; sent: ProSignRequest[] }>(
    `${staff(tenantId)}/orders/${encodeURIComponent(number)}`,
  );
export const sendForSignature = (
  tenantId: string,
  body: { order_id: string; paper_id: string; doctor_id: string; document_id: string; note: string },
) => apiCall<ProSignRequest>(`${staff(tenantId)}/signatures`, { method: "POST", body });
export const fetchSignatures = (tenantId: string, status: string) =>
  apiCall<{ requests: ProSignRequest[]; total: number }>(
    `${staff(tenantId)}/signatures?limit=200${status ? `&status=${status}` : ""}`,
  );
export const withdrawSignature = (tenantId: string, requestId: string, reason: string) =>
  apiCall<unknown>(`${staff(tenantId)}/signatures/${requestId}/withdraw`, { method: "POST", body: { reason } });
export const fetchShares = (tenantId: string) =>
  apiCall<{ shares: ProShare[]; total: number }>(`${staff(tenantId)}/shares?limit=200`);
export const shareOrder = (tenantId: string, body: { order_id: string; place_id: string; note: string }) =>
  apiCall<ProShare>(`${staff(tenantId)}/shares`, { method: "POST", body });
export const unshareOrder = (tenantId: string, shareId: string) =>
  apiCall<unknown>(`${staff(tenantId)}/shares/${shareId}/withdraw`, { method: "POST" });
export const fetchProfileRequests = (tenantId: string, status: string) =>
  apiCall<{ requests: ProProfileRequest[]; total: number }>(`${staff(tenantId)}/profile-requests?limit=200&status=${status}`);
export const decideProfileRequest = (tenantId: string, requestId: string, approve: boolean, reason: string) =>
  apiCall<ProProfileRequest>(`${staff(tenantId)}/profile-requests/${requestId}/decision`, {
    method: "POST",
    body: { approve, reason },
  });
export const fetchProSettings = (tenantId: string) => apiCall<ProSettings>(`${staff(tenantId)}/settings`);
export const saveProSettings = (tenantId: string, body: Omit<ProSettings, "updated_at">) =>
  apiCall<ProSettings>(`${staff(tenantId)}/settings`, { method: "PUT", body });

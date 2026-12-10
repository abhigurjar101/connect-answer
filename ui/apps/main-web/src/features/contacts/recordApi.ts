import type { PermissionCode } from "@connect/permissions";

import { guarded, NoAccessError } from "../../lib/access";
import { api, apiCall, ApiError } from "../../lib/api";
import type { Contact, ContactInput } from "./api";

/**
 * The calls around a contact's record (recent, quick add, alerts, allergies and conditions,
 * history, equipment, face sheet, messaging from the record, settings and branch access).
 * The routes are newer than the generated client, so they go through `apiCall` with the
 * types below, which follow `contacts/api/record_routes.py`.
 */

const base = (tenantId: string) => `/tenants/${tenantId}/contacts`;

/** A permission the generated catalog does not list yet: a refusal still names it. */
async function newGuard<T>(permission: string, what: string, call: () => Promise<T>): Promise<T> {
  try {
    return await call();
  } catch (caught: unknown) {
    if (caught instanceof ApiError && caught.status === 403 && caught.code === "permission_denied") {
      throw new NoAccessError(permission as PermissionCode, what, caught.correlationId, LABELS[permission]);
    }
    throw caught;
  }
}

const LABELS: Record<string, string> = {
  "contacts.settings.change": "Changing the contacts settings: birthday greetings, the identity lock and who sees which branch",
  "contacts.identity.unlock": "Changing a person's names and birth date after a device is registered to them",
};

const see = <T>(what: string, call: () => Promise<T>) => guarded("contacts.see", what, call);
const change = <T>(what: string, call: () => Promise<T>) => guarded("contacts.change", what, call);

/* ---------- recent, autocomplete, quick add ---------- */

export interface ContactPick {
  id: string;
  label: string;
  dob: string;
  active: boolean;
}

export const fetchRecent = (tenantId: string) =>
  see("your recent contacts", () => apiCall<{ contacts: Contact[]; total: number }>(`${base(tenantId)}/recent`)).then((found) => found.contacts);

export const markOpened = (tenantId: string, id: string) => apiCall<null>(`${base(tenantId)}/${id}/opened`, { method: "POST" });

export const autocomplete = (tenantId: string, q: string) =>
  see("the contacts", () => apiCall<{ contacts: ContactPick[] }>(`${base(tenantId)}/autocomplete?q=${encodeURIComponent(q)}`)).then(
    (found) => found.contacts,
  );

export interface FirstOrderLine {
  code: string;
  quantity: number;
}

export interface FirstOrder {
  order_type: string;
  branch_id: string | null;
  needed_date: string;
  lines: FirstOrderLine[];
}

export interface QuickAdded {
  contact: Contact | null;
  duplicates: Contact[];
  order_id: string | null;
  order_number: string;
}

/** Adds a contact and, when asked, their first order. A likely duplicate comes back in
 *  `duplicates` with nothing added; send again with `allow_duplicate` to add anyway. */
export const quickAdd = (tenantId: string, contact: ContactInput & { allow_duplicate?: boolean }, order: FirstOrder | null) =>
  change("adding contacts", () =>
    apiCall<QuickAdded>(`${base(tenantId)}/quick-add`, { method: "POST", body: { contact, order } }),
  );

/* ---------- branches and settings ---------- */

export interface BranchName {
  id: string;
  name: string;
}

export const fetchBranchNames = (tenantId: string) =>
  see("the branches", () => apiCall<{ branches: BranchName[] }>(`${base(tenantId)}/branches`)).then((found) => found.branches);

export type BirthdayChannel = "text" | "email" | "text_then_email";

export interface ContactsSettings {
  birthday_greetings: boolean;
  birthday_channel: BirthdayChannel;
  lock_identity: boolean;
  updated_at?: string | null;
  updated_by?: string | null;
}

export const fetchContactsSettings = (tenantId: string) =>
  see("the contacts settings", () => apiCall<ContactsSettings>(`${base(tenantId)}/settings`));

export const saveContactsSettings = (tenantId: string, body: ContactsSettings) =>
  newGuard("contacts.settings.change", "changing the contacts settings", () =>
    apiCall<ContactsSettings>(`${base(tenantId)}/settings`, {
      method: "PUT",
      body: { birthday_greetings: body.birthday_greetings, birthday_channel: body.birthday_channel, lock_identity: body.lock_identity },
    }),
  );

export interface BranchAccess {
  user_id: string;
  branch_ids: string[];
}

export const fetchBranchAccess = (tenantId: string) =>
  newGuard("contacts.settings.change", "who sees which branch", () =>
    apiCall<{ people: BranchAccess[] }>(`${base(tenantId)}/branch-access`),
  ).then((found) => found.people);

export const saveBranchAccess = (tenantId: string, userId: string, branchIds: string[]) =>
  newGuard("contacts.settings.change", "changing who sees which branch", () =>
    apiCall<BranchAccess>(`${base(tenantId)}/branch-access/${userId}`, { method: "PUT", body: { branch_ids: branchIds } }),
  );

/* ---------- alerts ---------- */

export type AlertKind = "vip" | "insurance" | "other";

export interface HeaderAlert {
  kind: string;
  label: string;
  text: string;
  alert_id: string | null;
  clinical_id: string | null;
}

export const fetchHeaderAlerts = (tenantId: string, id: string) =>
  see("this contact's alerts", () => apiCall<{ alerts: HeaderAlert[]; medical_hidden: boolean }>(`${base(tenantId)}/${id}/header-alerts`));

export interface ContactAlert {
  id: string;
  kind: AlertKind;
  label: string;
  text: string;
  active: boolean;
  created_at: string;
  created_by: string | null;
  updated_at: string;
}

export interface AlertInput {
  kind: AlertKind;
  text: string;
  active: boolean;
}

export const fetchAlerts = (tenantId: string, id: string) =>
  see("this contact's alerts", () => apiCall<{ alerts: ContactAlert[] }>(`${base(tenantId)}/${id}/alerts`)).then((found) => found.alerts);

export const addAlert = (tenantId: string, id: string, body: AlertInput) =>
  change("adding alerts", () => apiCall<ContactAlert>(`${base(tenantId)}/${id}/alerts`, { method: "POST", body }));

export const changeAlert = (tenantId: string, id: string, alertId: string, body: AlertInput) =>
  change("changing alerts", () => apiCall<ContactAlert>(`${base(tenantId)}/${id}/alerts/${alertId}`, { method: "PUT", body }));

/* ---------- allergies and conditions ---------- */

export type ClinicalKind = "allergy" | "disease";
export type Severity = "" | "mild" | "moderate" | "severe";

export interface ClinicalInput {
  kind: ClinicalKind;
  name: string;
  code: string;
  reaction: string;
  severity: Severity;
  onset: string;
  note: string;
  alert: boolean;
  active: boolean;
}

export interface ClinicalEntry extends ClinicalInput {
  id: string;
  created_at: string;
  updated_at: string;
  updated_by: string | null;
}

export const fetchClinical = (tenantId: string, id: string) =>
  guarded("contacts.patient_profile.see", "the allergies and conditions", () =>
    apiCall<{ entries: ClinicalEntry[] }>(`${base(tenantId)}/${id}/clinical`),
  ).then((found) => found.entries);

export const addClinical = (tenantId: string, id: string, body: ClinicalInput) =>
  guarded("contacts.patient_profile.change", "adding allergies and conditions", () =>
    apiCall<ClinicalEntry>(`${base(tenantId)}/${id}/clinical`, { method: "POST", body }),
  );

export const changeClinical = (tenantId: string, id: string, entryId: string, body: ClinicalInput) =>
  guarded("contacts.patient_profile.change", "changing allergies and conditions", () =>
    apiCall<ClinicalEntry>(`${base(tenantId)}/${id}/clinical/${entryId}`, { method: "PUT", body }),
  );

/* ---------- history, channels, equipment ---------- */

export interface FieldChange {
  name: string;
  label: string;
  before: string;
  after: string;
}

export interface ChangeEntry {
  id: string;
  part: string;
  what: string;
  at: string;
  by: string | null;
  changes: FieldChange[];
}

export const fetchHistory = (tenantId: string, id: string) =>
  see("this contact's history", () => apiCall<{ changes: ChangeEntry[]; medical_hidden: boolean }>(`${base(tenantId)}/${id}/history`));

export type Purpose = "transactional" | "care" | "marketing";

export interface ChannelAnswer {
  channel: "text" | "email" | "voice";
  label: string;
  allowed: boolean;
  reason: string;
  address: string;
}

export const fetchChannels = (tenantId: string, id: string, purpose: Purpose) =>
  see("how this contact may be reached", () =>
    apiCall<{ channels: ChannelAnswer[] }>(`${base(tenantId)}/${id}/allowed-channels?purpose=${purpose}`),
  ).then((found) => found.channels);

export interface EquipmentLine {
  order_id: string;
  order_number: string;
  code: string;
  item_name: string;
  quantity: number;
  serial: string;
  serial_status: string;
  delivered_on: string;
  purpose: string;
  with_person: boolean;
}

export const fetchEquipment = (tenantId: string, id: string) =>
  see("this contact's equipment", () => apiCall<{ equipment: EquipmentLine[] }>(`${base(tenantId)}/${id}/equipment`)).then(
    (found) => found.equipment,
  );

/* ---------- face sheet ---------- */

/** Downloads the printable face sheet (a PDF), which `apiCall` cannot read as JSON. */
export async function downloadFaceSheet(tenantId: string, id: string, fileName: string): Promise<void> {
  const response = await fetch(api.url(`${base(tenantId)}/${id}/face-sheet`), { credentials: "include", headers: { accept: "application/pdf" } });
  if (response.status === 403) throw new NoAccessError("contacts.see", "this contact's face sheet");
  if (!response.ok) throw new ApiError(response.status, "face_sheet", "The face sheet could not be made. Try again.");
  const url = URL.createObjectURL(await response.blob());
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = fileName;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export const fileFaceSheet = (tenantId: string, id: string) =>
  change("filing the face sheet", () => apiCall<{ document_id: string }>(`${base(tenantId)}/${id}/face-sheet/file`, { method: "POST" }));

/* ---------- message from the record ---------- */

export interface SentMessage {
  message: { id: string; channel: string; status: string; problem?: string; address: string };
  links: { id: string; document_id: string }[];
}

export interface RecordMessage {
  channel: "text" | "email" | "voice";
  body: string;
  purpose: Purpose;
  document_ids: string[];
  days: number;
}

export const sendFromRecord = (tenantId: string, id: string, body: RecordMessage) =>
  guarded("messaging.send", "sending messages", () =>
    apiCall<SentMessage>(`/tenants/${tenantId}/messaging/contacts/${id}/send`, { method: "POST", body }),
  );

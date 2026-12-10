import {
  addContactApiV1TenantsTenantIdContactsPost,
  addContactLinkApiV1TenantsTenantIdContactsContactIdLinksPost,
  changeContactApiV1TenantsTenantIdContactsContactIdPut,
  changeContactLinkApiV1TenantsTenantIdContactsContactIdLinksLinkIdPut,
  deactivateContactApiV1TenantsTenantIdContactsContactIdDeactivatePost,
  getContactApiV1TenantsTenantIdContactsContactIdGet,
  getPatientProfileApiV1TenantsTenantIdContactsContactIdPatientProfileGet,
  listContactsApiV1TenantsTenantIdContactsGet,
  listContactLinksApiV1TenantsTenantIdContactsContactIdLinksGet,
  listContactMergesApiV1TenantsTenantIdContactsContactIdMergesGet,
  mergeContactApiV1TenantsTenantIdContactsContactIdMergePost,
  putPatientProfileApiV1TenantsTenantIdContactsContactIdPatientProfilePut,
  reactivateContactApiV1TenantsTenantIdContactsContactIdReactivatePost,
  recordContactCallConsentApiV1TenantsTenantIdContactsContactIdConsentCallPut,
  removeContactLinkApiV1TenantsTenantIdContactsContactIdLinksLinkIdDelete,
  type CallConsentBody,
  type ContactAddResponse,
  type ContactBody,
  type ContactLinkModel,
  type ContactMergeModel,
  type ContactModel,
  type PatientProfileBody,
  type PatientProfileModel,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { apiCall } from "../../lib/api";
import { only, type Page } from "../records/hooks";

/**
 * The contacts screens' calls to the `contacts` module's routes, through the generated
 * client. A refusal for want of a permission becomes a `NoAccessError` naming it.
 */

/** The per-channel do-not-contact flags and the branch, newer than the generated types. */
export interface ContactExtras {
  do_not_text?: boolean;
  do_not_email?: boolean;
  do_not_call?: boolean;
  branch_id?: string | null;
}

export type Contact = ContactModel & ContactExtras & {
  /** Set when one contact is read: a device is registered to them and the names and
   *  birth date are locked. */
  identity_locked?: boolean | null;
};
export type ContactInput = ContactBody & ContactExtras;
export type ContactLink = ContactLinkModel;
export type ContactMerge = ContactMergeModel;
export type PatientProfile = PatientProfileModel;
export type PatientProfileInput = PatientProfileBody;

export interface ContactSearch {
  q?: string;
  inactive?: boolean;
  phone?: string;
  member_id?: string;
  order_number?: string;
  branch_id?: string;
  /** The patient's id in an earlier system (needs the patient profile permission). */
  legacy_ref?: string;
  /** An order's id in an earlier system. */
  order_external_id?: string;
  /** A shipment's tracking number. */
  tracking?: string;
  limit?: number;
  offset?: number;
}

export const fetchContacts = (tenantId: string, search: ContactSearch = {}): Promise<Page<Contact>> =>
  guarded("contacts.see", "the contacts", (): Promise<{ contacts: Contact[]; total: number }> => {
    const { phone, member_id, order_number, branch_id, legacy_ref, order_external_id, tracking, ...plain } = search;
    const extra = only({ phone, member_id, order_number, branch_id, legacy_ref, order_external_id, tracking });
    if (Object.keys(extra).length === 0) return listContactsApiV1TenantsTenantIdContactsGet(tenantId, only({ ...plain }));
    // The phone, member id, order number, branch, legacy id and tracking filters are newer than the generated client.
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries({ ...only({ ...plain }), ...extra })) if (value !== undefined) query.set(key, String(value));
    return apiCall(`/tenants/${tenantId}/contacts?${query.toString()}`);
  }).then((found) => ({ rows: found.contacts, total: found.total }));

export const fetchContact = (tenantId: string, id: string) =>
  guarded("contacts.see", "this contact", () => getContactApiV1TenantsTenantIdContactsContactIdGet(tenantId, id));

/** Adds a contact. When it looks like someone already there, nothing is added and the
 *  likely matches come back in `duplicates`; send again with `allowDuplicate` to add anyway. */
export const addContact = (tenantId: string, contact: ContactInput, allowDuplicate = false): Promise<ContactAddResponse> =>
  guarded("contacts.change", "adding contacts", () =>
    addContactApiV1TenantsTenantIdContactsPost(tenantId, allowDuplicate ? { ...contact, allow_duplicate: true } : contact),
  );

export const saveContact = (tenantId: string, id: string, contact: ContactInput) =>
  guarded("contacts.change", "changing contacts", () => changeContactApiV1TenantsTenantIdContactsContactIdPut(tenantId, id, contact));

/** Record the contact's consent to calls, and whether a written permission is on file
 *  (Medicare's supplier call rule): how it was given and the wording version. */
export const recordCallConsent = (tenantId: string, id: string, body: CallConsentBody) =>
  guarded("contacts.change", "recording consent to calls", () =>
    recordContactCallConsentApiV1TenantsTenantIdContactsContactIdConsentCallPut(tenantId, id, body),
  );

export const setContactActive = (tenantId: string, id: string, active: boolean) =>
  guarded("contacts.change", active ? "reactivating contacts" : "deactivating contacts", () =>
    active
      ? reactivateContactApiV1TenantsTenantIdContactsContactIdReactivatePost(tenantId, id)
      : deactivateContactApiV1TenantsTenantIdContactsContactIdDeactivatePost(tenantId, id),
  );

export const fetchLinks = (tenantId: string, id: string) =>
  guarded("contacts.see", "this contact's links", () => listContactLinksApiV1TenantsTenantIdContactsContactIdLinksGet(tenantId, id)).then(
    (found) => found.links,
  );

export const addLink = (tenantId: string, id: string, linkedId: string, kind: string, notes: string, relationship = "") =>
  guarded("contacts.change", "linking contacts", () =>
    addContactLinkApiV1TenantsTenantIdContactsContactIdLinksPost(tenantId, id, { linked_contact_id: linkedId, kind, notes, ...(relationship ? { relationship } : {}) }),
  );

export const changeLink = (tenantId: string, id: string, linkId: string, kind: string, notes: string) =>
  guarded("contacts.change", "changing links", () =>
    changeContactLinkApiV1TenantsTenantIdContactsContactIdLinksLinkIdPut(tenantId, id, linkId, { kind, notes }),
  );

export const removeLink = (tenantId: string, id: string, linkId: string) =>
  guarded("contacts.change", "removing links", () =>
    removeContactLinkApiV1TenantsTenantIdContactsContactIdLinksLinkIdDelete(tenantId, id, linkId),
  ).then((found) => found.links);

/** Merges the record `mergedId` into `keptId`. The merged record stays, inactive. */
export const mergeContacts = (tenantId: string, keptId: string, mergedId: string) =>
  guarded("contacts.merge", "merging contacts", () =>
    mergeContactApiV1TenantsTenantIdContactsContactIdMergePost(tenantId, keptId, { merged_id: mergedId }),
  );

export const fetchMerges = (tenantId: string, id: string) =>
  guarded("contacts.see", "this contact's merges", () => listContactMergesApiV1TenantsTenantIdContactsContactIdMergesGet(tenantId, id)).then(
    (found) => found.merges,
  );

/** The sealed medical part. Loaded only when someone opens it. */
export const fetchProfile = (tenantId: string, id: string) =>
  guarded("contacts.patient_profile.see", "the patient profile", () =>
    getPatientProfileApiV1TenantsTenantIdContactsContactIdPatientProfileGet(tenantId, id),
  );

export const saveProfile = (tenantId: string, id: string, profile: PatientProfileInput) =>
  guarded("contacts.patient_profile.change", "changing the patient profile", () =>
    putPatientProfileApiV1TenantsTenantIdContactsContactIdPatientProfilePut(tenantId, id, profile),
  );

/** "Pat Q. Exampleson" */
export function nameOf(contact: Pick<Contact, "first_name" | "last_name" | "middle_name">): string {
  return [contact.first_name, contact.middle_name, contact.last_name].filter(Boolean).join(" ");
}

/** The fields a person edits, from a saved contact. */
export function inputOf(contact: Contact): ContactInput {
  return {
    first_name: contact.first_name,
    last_name: contact.last_name,
    middle_name: contact.middle_name,
    title: contact.title,
    suffix: contact.suffix,
    dob: contact.dob,
    gender: contact.gender,
    marital_status: contact.marital_status,
    language: contact.language,
    contact_methods: contact.contact_methods,
    phone: contact.phone,
    mobile: contact.mobile,
    work_phone: contact.work_phone,
    email: contact.email,
    address: contact.address,
    address2: contact.address2,
    city: contact.city,
    state: contact.state,
    zip: contact.zip,
    county: contact.county,
    time_zone: contact.time_zone,
    addresses: contact.addresses,
    do_not_contact: contact.do_not_contact,
    do_not_text: contact.do_not_text ?? false,
    do_not_email: contact.do_not_email ?? false,
    do_not_call: contact.do_not_call ?? false,
    branch_id: contact.branch_id ?? null,
  };
}

export const noContact: ContactInput = {
  first_name: "",
  last_name: "",
  middle_name: "",
  title: "",
  suffix: "",
  dob: "",
  gender: "",
  marital_status: "",
  language: "",
  contact_methods: [],
  phone: "",
  mobile: "",
  work_phone: "",
  email: "",
  address: "",
  address2: "",
  city: "",
  state: "",
  zip: "",
  county: "",
  time_zone: "",
  addresses: [],
  do_not_contact: false,
  do_not_text: false,
  do_not_email: false,
  do_not_call: false,
  branch_id: null,
};

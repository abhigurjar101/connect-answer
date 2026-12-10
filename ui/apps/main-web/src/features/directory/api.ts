import {
  addDirectoryPersonApiV1TenantsTenantIdDirectoryPeoplePost,
  addDirectoryPlaceApiV1TenantsTenantIdDirectoryPlacesPost,
  changeDirectoryPersonApiV1TenantsTenantIdDirectoryPeoplePersonIdPut,
  changeDirectoryPlaceApiV1TenantsTenantIdDirectoryPlacesPlaceIdPut,
  deactivateDirectoryPersonApiV1TenantsTenantIdDirectoryPeoplePersonIdDeactivatePost,
  deactivateDirectoryPlaceApiV1TenantsTenantIdDirectoryPlacesPlaceIdDeactivatePost,
  getDirectoryPersonApiV1TenantsTenantIdDirectoryPeoplePersonIdGet,
  listDirectoryPeopleApiV1TenantsTenantIdDirectoryPeopleGet,
  listDirectoryPlacesApiV1TenantsTenantIdDirectoryPlacesGet,
  reactivateDirectoryPersonApiV1TenantsTenantIdDirectoryPeoplePersonIdReactivatePost,
  reactivateDirectoryPlaceApiV1TenantsTenantIdDirectoryPlacesPlaceIdReactivatePost,
  type DirectoryPersonBody,
  type DirectoryPersonDetailsModel,
  type DirectoryPersonModel,
  type DirectoryPlaceBody,
  type DirectoryPlaceDetailsModel,
  type DirectoryPlaceModel,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { apiCall } from "../../lib/api";
import { only, type Page } from "../records/hooks";

/** The directory screens' calls to the `directory` module's routes: the outside people
 *  (doctors and other prescribers) and places (facilities) a client works with, their
 *  facility groups and links, the public NPI registry and the PECOS check. */

/** One stretch of a day the office is open, in its local time. Day 0 is Monday. */
export interface WorkingSpan {
  day: number;
  opens: string;
  closes: string;
}

/** What a doctor's and a place's record carry beyond the generated types (t_0079). */
interface RecordExtras {
  /** How they want documents sent: a code of the `doctor_contact_preference` list. */
  contact_preference?: string;
  medicaid_id?: string;
  medicaid_state?: string;
  working_hours?: WorkingSpan[];
  /** The marketing rep: one of the organization's people. */
  rep_user_id?: string | null;
}

/** A doctor's plainer details (t_0086): the old screen's prefix, middle name, mobile,
 *  second rep, rule group (`doctor_rule_group`), Medicaid taxonomy and so on. */
export type PersonDetails = DirectoryPersonDetailsModel;

/** A place's plainer details, the old CRM tab's values among them (t_0086). */
export type PlaceDetails = DirectoryPlaceDetailsModel;

/** A facility group's code and contacts (t_0086). */
export interface GroupDetails {
  code: string;
  phone: string;
  fax: string;
  email: string;
}

export const NO_PERSON_DETAILS: Required<PersonDetails> = {
  prefix: "",
  middle_name: "",
  mobile: "",
  secondary_rep_user_id: null,
  is_facility: false,
  is_marketing_rep: false,
  rule_group: "",
  medicaid_primary: false,
  medicaid_taxonomy: "",
  additional_notes: "",
};

export const NO_PLACE_DETAILS: Required<PlaceDetails> = {
  commercial_no: "",
  location_id: "",
  custom_first: "",
  custom_second: "",
  mobile: "",
  secondary_rep_user_id: null,
  additional_notes: "",
  lead_source: "",
  sales_stage: "",
  next_step: "",
  crm_description: "",
  crm_probability: null,
};

export const NO_GROUP_DETAILS: GroupDetails = { code: "", phone: "", fax: "", email: "" };

/** A saved record carries its details and the loader's legacy id. A body may leave the
 *  details out, which keeps the saved ones. */
export type Person = DirectoryPersonModel & RecordExtras & { pecos_enrolled?: boolean | null; pecos_checked_at?: string | null };
export type PersonInput = DirectoryPersonBody & RecordExtras;
export type Place = DirectoryPlaceModel & RecordExtras & { email?: string };
export type PlaceInput = DirectoryPlaceBody & RecordExtras & { email?: string };

export const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"] as const;

/** Working hours as a person reads them: "Monday 08:00 to 12:00, 13:00 to 17:00". */
export function hoursText(spans: WorkingSpan[] | undefined): string[] {
  const byDay = new Map<number, string[]>();
  for (const span of [...(spans ?? [])].sort((a, b) => a.day - b.day || a.opens.localeCompare(b.opens))) {
    byDay.set(span.day, [...(byDay.get(span.day) ?? []), `${span.opens} to ${span.closes}`]);
  }
  return [...byDay.entries()].map(([day, times]) => `${DAYS[day] ?? ""} ${times.join(", ")}`);
}

export interface Group {
  id: string;
  name: string;
  notes: string;
  active: boolean;
  place_count: number;
  created_at: string;
  created_by: string | null;
  updated_at: string;
  updated_by: string | null;
  details?: GroupDetails;
}

export interface Link {
  person_id: string;
  place_id: string;
  main: boolean;
  note: string;
  created_at: string;
  created_by: string | null;
}

export interface NpiResult {
  npi: string;
  kind: "person" | "place";
  active: boolean;
  name: string;
  first_name: string;
  last_name: string;
  credential: string;
  organization: string;
  line1: string;
  line2: string;
  city: string;
  state: string;
  zip: string;
  phone: string;
  fax: string;
  taxonomy: string;
  /** The directory's entry with this NPI already, if any. */
  person_id: string | null;
  place_id: string | null;
}

export interface NpiSearch {
  npi?: string;
  first_name?: string;
  last_name?: string;
  organization?: string;
  city?: string;
  state?: string;
  postal_code?: string;
  taxonomy?: string;
  kind?: "" | "person" | "place";
}

export interface NpiAdded {
  kind: "person" | "place";
  created: boolean;
  person: Person | null;
  place: Place | null;
}

const base = (tenantId: string) => `/tenants/${tenantId}/directory`;
const send = (method: string, body?: unknown) => ({ method, body });

export interface DirectorySearch {
  q?: string;
  inactive?: boolean;
  limit?: number;
  offset?: number;
}

const see = <T>(what: string, call: () => Promise<T>) => guarded("directory.see", what, call);
const change = <T>(what: string, call: () => Promise<T>) => guarded("directory.change", what, call);

export const fetchPeople = (tenantId: string, search: DirectorySearch = {}): Promise<Page<Person>> =>
  see("the directory's people", () => listDirectoryPeopleApiV1TenantsTenantIdDirectoryPeopleGet(tenantId, only({ ...search }))).then((found) => ({
    rows: found.people,
    total: found.total,
  }));

export const fetchPerson = (tenantId: string, id: string) =>
  see("this person", () => getDirectoryPersonApiV1TenantsTenantIdDirectoryPeoplePersonIdGet(tenantId, id));

export const addPerson = (tenantId: string, person: PersonInput) =>
  change("adding people to the directory", () => addDirectoryPersonApiV1TenantsTenantIdDirectoryPeoplePost(tenantId, person));

export const savePerson = (tenantId: string, id: string, person: PersonInput) =>
  change("changing the directory", () => changeDirectoryPersonApiV1TenantsTenantIdDirectoryPeoplePersonIdPut(tenantId, id, person));

export const setPersonActive = (tenantId: string, id: string, active: boolean) =>
  change(active ? "reactivating people" : "deactivating people", () =>
    active
      ? reactivateDirectoryPersonApiV1TenantsTenantIdDirectoryPeoplePersonIdReactivatePost(tenantId, id)
      : deactivateDirectoryPersonApiV1TenantsTenantIdDirectoryPeoplePersonIdDeactivatePost(tenantId, id),
  );

export const fetchPlaces = (tenantId: string, search: DirectorySearch = {}): Promise<Page<Place>> =>
  see("the directory's places", () => listDirectoryPlacesApiV1TenantsTenantIdDirectoryPlacesGet(tenantId, only({ ...search }))).then((found) => ({
    rows: found.places,
    total: found.total,
  }));

export const addPlace = (tenantId: string, place: PlaceInput) =>
  change("adding places to the directory", () => addDirectoryPlaceApiV1TenantsTenantIdDirectoryPlacesPost(tenantId, place));

export const savePlace = (tenantId: string, id: string, place: PlaceInput) =>
  change("changing the directory", () => changeDirectoryPlaceApiV1TenantsTenantIdDirectoryPlacesPlaceIdPut(tenantId, id, place));

export const setPlaceActive = (tenantId: string, id: string, active: boolean) =>
  change(active ? "reactivating places" : "deactivating places", () =>
    active
      ? reactivateDirectoryPlaceApiV1TenantsTenantIdDirectoryPlacesPlaceIdReactivatePost(tenantId, id)
      : deactivateDirectoryPlaceApiV1TenantsTenantIdDirectoryPlacesPlaceIdDeactivatePost(tenantId, id),
  );

export const fetchPlace = (tenantId: string, id: string) => see("this place", () => apiCall<Place>(`${base(tenantId)}/places/${id}`));

/* ---------- PECOS and the NPI registry ---------- */

export const checkPecos = (tenantId: string, id: string) => see("checking PECOS", () => apiCall<Person>(`${base(tenantId)}/people/${id}/pecos`, send("POST")));

/* ---------- exclusion screening (OIG LEIE; SAM.gov needs an account) ---------- */

export interface ExclusionEntry {
  last_name: string;
  first_name: string;
  organization: string;
  npi: string;
  specialty: string;
  state: string;
  exclusion_type: string;
  excluded_on: string;
  reinstated_on: string;
  /** "npi" or "name". A name match may be someone else. */
  matched_by: string;
}

export interface ExclusionCheck {
  id: string;
  person_id: string;
  source: string;
  source_label: string;
  /** `no_match`, `possible_match`, `not_checked`, or a person's review: `confirmed`, `cleared`. */
  outcome: "no_match" | "possible_match" | "not_checked" | "confirmed" | "cleared";
  needs_review: boolean;
  reason: string;
  matches: ExclusionEntry[];
  list_date: string;
  checked_at: string;
  checked_by: string | null;
  review_item_id: string | null;
  reviews_check_id: string | null;
}

export interface ExclusionStatus {
  /** False while no exclusion list is switched on: a check records "not checked". */
  configured: boolean;
  latest: ExclusionCheck | null;
  history: ExclusionCheck[];
}

export const fetchExclusions = (tenantId: string, id: string) =>
  see("the doctor's exclusion checks", () => apiCall<ExclusionStatus>(`${base(tenantId)}/people/${id}/exclusions`));

export const checkExclusions = (tenantId: string, id: string) =>
  see("checking exclusion lists", () => apiCall<ExclusionStatus>(`${base(tenantId)}/people/${id}/exclusions/check`, send("POST")));

export const reviewExclusion = (tenantId: string, checkId: string, decision: "cleared" | "confirmed", note: string) =>
  change("reviewing an exclusion check", () => apiCall<ExclusionStatus>(`${base(tenantId)}/exclusion-checks/${checkId}/review`, send("POST", { decision, note })));

export const searchRegistry = (tenantId: string, search: NpiSearch) => {
  const query = new URLSearchParams(Object.entries(search).filter((entry): entry is [string, string] => typeof entry[1] === "string" && entry[1].trim() !== "")).toString();
  return see("searching the NPI registry", () => apiCall<{ results: NpiResult[]; ready: boolean }>(`${base(tenantId)}/npi-registry${query ? `?${query}` : ""}`));
};

export const addFromRegistry = (tenantId: string, npi: string) => change("adding from the NPI registry", () => apiCall<NpiAdded>(`${base(tenantId)}/npi-registry/${npi}/add`, send("POST")));

/* ---------- facility groups ---------- */

export const fetchGroups = (tenantId: string, inactive = false) =>
  see("the facility groups", () => apiCall<{ groups: Group[] }>(`${base(tenantId)}/groups${inactive ? "?inactive=true" : ""}`)).then((found) => found.groups);

export type GroupInput = { name: string; notes: string; details?: GroupDetails };

export const addGroup = (tenantId: string, body: GroupInput) => change("adding facility groups", () => apiCall<Group>(`${base(tenantId)}/groups`, send("POST", body)));

export const saveGroup = (tenantId: string, id: string, body: GroupInput) => change("changing facility groups", () => apiCall<Group>(`${base(tenantId)}/groups/${id}`, send("PUT", body)));

export const setGroupActive = (tenantId: string, id: string, active: boolean) =>
  change(active ? "reactivating facility groups" : "deactivating facility groups", () => apiCall<Group>(`${base(tenantId)}/groups/${id}/${active ? "reactivate" : "deactivate"}`, send("POST")));

export const fetchGroupPlaces = (tenantId: string, id: string) => see("the group's places", () => apiCall<{ places: Place[] }>(`${base(tenantId)}/groups/${id}/places`)).then((found) => found.places);

export const addGroupPlace = (tenantId: string, id: string, placeId: string) =>
  change("changing facility groups", () => apiCall<{ places: Place[] }>(`${base(tenantId)}/groups/${id}/places`, send("POST", { place_id: placeId })));

export const removeGroupPlace = (tenantId: string, id: string, placeId: string) =>
  change("changing facility groups", () => apiCall<{ places: Place[] }>(`${base(tenantId)}/groups/${id}/places/${placeId}`, send("DELETE")));

export const fetchPlaceGroups = (tenantId: string, placeId: string) =>
  see("the place's groups", () => apiCall<{ groups: Group[] }>(`${base(tenantId)}/places/${placeId}/groups`)).then((found) => found.groups);

/* ---------- doctor-to-place links ---------- */

export const fetchPersonPlaces = (tenantId: string, personId: string) =>
  see("where the doctor works", () => apiCall<{ places: { link: Link; place: Place }[] }>(`${base(tenantId)}/people/${personId}/places`)).then((found) => found.places);

export const fetchPlacePeople = (tenantId: string, placeId: string) =>
  see("the doctors at this place", () => apiCall<{ people: { link: Link; person: Person }[] }>(`${base(tenantId)}/places/${placeId}/people`)).then((found) => found.people);

export const saveLink = (tenantId: string, body: { person_id: string; place_id: string; main: boolean; note: string }) =>
  change("linking doctors and places", () => apiCall<Link>(`${base(tenantId)}/links`, send("PUT", body)));

export const removeLink = (tenantId: string, personId: string, placeId: string) =>
  change("linking doctors and places", () => apiCall<unknown>(`${base(tenantId)}/links/${personId}/${placeId}`, send("DELETE")));

export const noPerson: PersonInput = {
  first_name: "",
  last_name: "",
  credential: "",
  npi: "",
  specialty: "",
  phone: "",
  fax: "",
  email: "",
  line1: "",
  line2: "",
  city: "",
  state: "",
  zip: "",
  practice_name: "",
  notes: "",
  contact_preference: "",
  medicaid_id: "",
  medicaid_state: "",
  working_hours: [],
  rep_user_id: null,
};

export const noPlace: PlaceInput = {
  name: "",
  kind: "",
  npi: "",
  phone: "",
  fax: "",
  email: "",
  line1: "",
  line2: "",
  city: "",
  state: "",
  zip: "",
  notes: "",
  contact_preference: "",
  medicaid_id: "",
  medicaid_state: "",
  working_hours: [],
  rep_user_id: null,
};

function extras(entry: RecordExtras): Required<RecordExtras> {
  return {
    contact_preference: entry.contact_preference ?? "",
    medicaid_id: entry.medicaid_id ?? "",
    medicaid_state: entry.medicaid_state ?? "",
    working_hours: entry.working_hours ?? [],
    rep_user_id: entry.rep_user_id ?? null,
  };
}

export function personInput(person: Person): PersonInput {
  const { first_name, last_name, credential, npi, specialty, phone, fax, email, line1, line2, city, state, zip, practice_name, notes } = person;
  return { first_name, last_name, credential, npi, specialty, phone, fax, email, line1, line2, city, state, zip, practice_name, notes, ...extras(person) };
}

export function placeInput(place: Place): PlaceInput {
  const { name, kind, npi, phone, fax, line1, line2, city, state, zip, notes } = place;
  return { name, kind, npi, phone, fax, email: place.email ?? "", line1, line2, city, state, zip, notes, ...extras(place) };
}

import {
  addIntegrationConnectionApiV1TenantsTenantIdIntegrationsConnectionsPost,
  addIntegrationMapApiV1TenantsTenantIdIntegrationsConnectionsConnectionIdMapsPost,
  changeIntegrationConnectionApiV1TenantsTenantIdIntegrationsConnectionsConnectionIdPut,
  getIntegrationConnectionApiV1TenantsTenantIdIntegrationsConnectionsConnectionIdGet,
  getIntegrationInboundApiV1TenantsTenantIdIntegrationsMessagesInMessageIdGet,
  getIntegrationOutboundApiV1TenantsTenantIdIntegrationsMessagesOutMessageIdGet,
  listIntegrationConnectionsApiV1TenantsTenantIdIntegrationsConnectionsGet,
  listIntegrationInboundApiV1TenantsTenantIdIntegrationsMessagesInGet,
  listIntegrationMapsApiV1TenantsTenantIdIntegrationsConnectionsConnectionIdMapsGet,
  listIntegrationMapVersionsApiV1TenantsTenantIdIntegrationsConnectionsConnectionIdMapsKindVersionsGet,
  listIntegrationOutboundApiV1TenantsTenantIdIntegrationsMessagesOutGet,
  rejectIntegrationInboundApiV1TenantsTenantIdIntegrationsMessagesInMessageIdRejectPost,
  resolveIntegrationInboundApiV1TenantsTenantIdIntegrationsMessagesInMessageIdResolvePost,
  retryIntegrationInboundApiV1TenantsTenantIdIntegrationsMessagesInMessageIdRetryPost,
  retryIntegrationOutboundApiV1TenantsTenantIdIntegrationsMessagesOutMessageIdRetryPost,
  type IntegrationAckModel,
  type IntegrationConnectionBody,
  type IntegrationConnectionModel,
  type IntegrationFieldMapModel,
  type IntegrationInboundDetail,
  type IntegrationInboundModel,
  type IntegrationMoveModel,
  type IntegrationObservationModel,
  type IntegrationOutboundDetail,
  type IntegrationOutboundModel,
  type IntegrationRawAckModel,
  type IntegrationRawMessage,
  type IntegrationResultBody,
  type IntegrationResultModel,
  type IntegrationRuleModel,
  type ListIntegrationConnectionsApiV1TenantsTenantIdIntegrationsConnectionsGetParams,
  type ListIntegrationInboundApiV1TenantsTenantIdIntegrationsMessagesInGetParams,
  type ListIntegrationOutboundApiV1TenantsTenantIdIntegrationsMessagesOutGetParams,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { apiCall } from "../../lib/api";
import { only, type Page } from "../records/hooks";

/** The integrations screens' calls: connections to outside systems, their versioned field
 *  maps, and the messages in and out with their history. Every list is searched, filtered,
 *  sorted and paged by the route. A message's payload comes only with that one message, and
 *  the screens never write it anywhere. */

export type Connection = IntegrationConnectionModel;
export type ConnectionInput = IntegrationConnectionBody;
export type FieldMap = IntegrationFieldMapModel;
export type Rule = IntegrationRuleModel;
export type Inbound = IntegrationInboundModel;
export type InboundDetail = IntegrationInboundDetail;
export type Outbound = IntegrationOutboundModel;
export type OutboundDetail = IntegrationOutboundDetail;
export type Move = IntegrationMoveModel;

export type InStatus = Inbound["status"];
export type OutStatus = Outbound["status"];

export const IN_STATUS: Record<InStatus, string> = {
  received: "Received",
  mapped: "Mapped",
  applied: "Applied",
  needs_person: "Needs a person",
  rejected: "Rejected",
};
export const OUT_STATUS: Record<OutStatus, string> = { queued: "Queued", sent: "Sent", failed: "Failed" };
export const CONNECTION_KIND: Record<Connection["kind"], string> = {
  health_system: "Health system",
  partner_portal: "Partner portal",
  lab: "Lab",
  other: "Other",
};
export const DIRECTION: Record<Connection["direction"], string> = { in: "In", out: "Out", both: "In and out" };

/** What a connection can ask to be sent (integrations `SUBSCRIPTIONS`). */
export const SUBSCRIPTIONS: Record<string, string> = {
  "order.status": "An order's status changes",
  "hl7.adt": "HL7: a patient is added or changed (ADT)",
  "hl7.siu": "HL7: a booking is made, moved, changed or cancelled (SIU)",
  "hl7.oru": "HL7: a result (ORU)",
  "hl7.dft": "HL7: the charges of a delivered order (DFT)",
};

/** The identifiers that may match a person; the first three are always used (rule I4). */
export const MATCH_FIELDS: Record<string, string> = {
  first_name: "First name",
  last_name: "Last name",
  dob: "Birth date",
  phone: "Phone",
  email: "Email",
  zip: "ZIP",
};
export const MATCH_REQUIRED = ["first_name", "last_name", "dob"];

/** Every field a message may fill (integrations `TARGETS`), by group, with its type. A
 *  default may be given for a text field only. */
export const TARGETS: { value: string; label: string; type: "text" | "date" | "items" }[] = [
  ["contact.external_id", "Contact: outside id", "text"],
  ["contact.first_name", "Contact: first name", "text"],
  ["contact.middle_name", "Contact: middle name", "text"],
  ["contact.last_name", "Contact: last name", "text"],
  ["contact.dob", "Contact: birth date", "date"],
  ["contact.gender", "Contact: gender", "text"],
  ["contact.phone", "Contact: phone", "text"],
  ["contact.mobile", "Contact: mobile", "text"],
  ["contact.email", "Contact: email", "text"],
  ["contact.address", "Contact: address", "text"],
  ["contact.address2", "Contact: address line 2", "text"],
  ["contact.city", "Contact: city", "text"],
  ["contact.state", "Contact: state", "text"],
  ["contact.zip", "Contact: ZIP", "text"],
  ["order.external_id", "Order: outside id", "text"],
  ["order.order_type", "Order: order type", "text"],
  ["order.order_date", "Order: order date", "date"],
  ["order.needed_date", "Order: needed date", "date"],
  ["order.prescriber_name", "Order: prescriber name", "text"],
  ["order.prescriber_npi", "Order: prescriber NPI", "text"],
  ["order.items", "Order: items (code and quantity)", "items"],
  ["document.reference", "Document: outside file reference", "text"],
  ["document.kind", "Document: kind", "text"],
  ["document.title", "Document: title", "text"],
  ["policy.payer_id", "Policy: payer id", "text"],
  ["policy.level", "Policy: level", "text"],
  ["policy.member_id", "Policy: member id", "text"],
  ["policy.group_number", "Policy: group number", "text"],
  ["policy.starts", "Policy: starts", "date"],
  ["policy.ends", "Policy: ends", "date"],
].map(([value, label, type]) => ({ value: value!, label: label!, type: type as "text" | "date" | "items" }));

export const targetLabel = (target: string) => TARGETS.find((item) => item.value === target)?.label ?? target;

/** Inbound moves a person may make (integrations status table). */
export const canRetryIn = (status: InStatus) => status === "needs_person" || status === "rejected";
export const canRejectIn = (status: InStatus) => status === "received" || status === "mapped" || status === "needs_person";
export const canResolveIn = (status: InStatus) => status === "needs_person";
export const canRetryOut = (status: OutStatus) => status === "failed";

const see = <T>(what: string, call: () => Promise<T>) => guarded("integrations.see", what, call);
const change = <T>(what: string, call: () => Promise<T>) => guarded("integrations.change", what, call);
const setup = <T>(what: string, call: () => Promise<T>) => guarded("integrations.settings.change", what, call);

/* ---------- connections ---------- */

export interface ConnectionSearch {
  q?: string;
  active?: string;
  direction?: string;
  sort?: string;
  limit?: number;
  offset?: number;
}

type ConnectionParams = ListIntegrationConnectionsApiV1TenantsTenantIdIntegrationsConnectionsGetParams;

export const fetchConnections = (tenantId: string, search: ConnectionSearch = {}): Promise<Page<Connection>> => {
  const { active, ...rest } = search;
  const params = only({ ...rest }) as ConnectionParams;
  if (active === "yes") params.active = true;
  if (active === "no") params.active = false;
  return see("the connections", () => listIntegrationConnectionsApiV1TenantsTenantIdIntegrationsConnectionsGet(tenantId, params)).then((found) => ({
    rows: found.connections,
    total: found.total,
  }));
};

export const fetchConnection = (tenantId: string, id: string) => see("this connection", () => getIntegrationConnectionApiV1TenantsTenantIdIntegrationsConnectionsConnectionIdGet(tenantId, id));

/** Words for a setting whose name looks like a secret (integrations rule I13). */
const SECRET_WORDS = ["password", "passwd", "secret", "token", "apikey", "api_key", "private", "credential", "passphrase"];

export const looksSecret = (key: string) => SECRET_WORDS.some((word) => key.toLowerCase().includes(word));

/** Why a connection cannot be saved as typed, or "" when it can. The API checks again. */
export function connectionProblem(input: ConnectionInput): string {
  if (!input.name.trim()) return "Give the connection a name.";
  for (const key of Object.keys(input.settings ?? {})) {
    if (!/^[a-z][a-z0-9_]{0,39}$/.test(key)) return `The setting "${key}" is named with lower case letters, digits and _.`;
    if (looksSecret(key)) return `The setting "${key}" looks like a secret. Keep it in the secret store and give only its name as the secret reference.`;
  }
  const ref = (input.secret_ref ?? "").trim();
  if (ref && !/^[a-z0-9][a-z0-9-]{2,126}$/.test(ref)) return "A secret reference is the secret's name in the secret store: lower case letters, digits and -.";
  const adapter = (input.adapter ?? "").trim();
  if (adapter && !/^[a-z][a-z0-9_]{0,39}$/.test(adapter)) return "An adapter is named with lower case letters, digits and _.";
  return "";
}

function connectionBody(input: ConnectionInput): ConnectionInput {
  const body: ConnectionInput = {
    name: input.name.trim(),
    kind: input.kind,
    direction: input.direction,
    active: input.active ?? false,
    settings: input.settings ?? {},
    secret_ref: (input.secret_ref ?? "").trim(),
    subscriptions: input.subscriptions ?? [],
    match_on: input.match_on ?? MATCH_REQUIRED,
  };
  if (input.adapter?.trim()) body.adapter = input.adapter.trim();
  return body;
}

export const addConnection = (tenantId: string, input: ConnectionInput) =>
  setup("adding connections", () => addIntegrationConnectionApiV1TenantsTenantIdIntegrationsConnectionsPost(tenantId, connectionBody(input)));

/** The route replaces every field, so the whole connection is sent back. */
export const saveConnection = (tenantId: string, id: string, input: ConnectionInput) =>
  setup("changing connections", () => changeIntegrationConnectionApiV1TenantsTenantIdIntegrationsConnectionsConnectionIdPut(tenantId, id, connectionBody(input)));

/** A connection as the form edits it. */
export function connectionInput(connection: Connection): ConnectionInput {
  return {
    name: connection.name,
    kind: connection.kind,
    direction: connection.direction,
    active: connection.active,
    adapter: connection.adapter,
    settings: { ...connection.settings },
    secret_ref: connection.secret_ref,
    subscriptions: [...connection.subscriptions],
    match_on: [...connection.match_on],
  };
}

/* ---------- field maps ---------- */

export const fetchMaps = (tenantId: string, connectionId: string) =>
  see("the field maps", () => listIntegrationMapsApiV1TenantsTenantIdIntegrationsConnectionsConnectionIdMapsGet(tenantId, connectionId));

export const fetchMapVersions = (tenantId: string, connectionId: string, kind: string) =>
  see("the field map's versions", () => listIntegrationMapVersionsApiV1TenantsTenantIdIntegrationsConnectionsConnectionIdMapsKindVersionsGet(tenantId, connectionId, kind));

/** Why a map cannot be saved as typed, or "" when it can (the API's own checks, said first). */
export function mapProblem(kind: string, rules: Rule[]): string {
  if (!/^[a-z][a-z0-9_.]{0,59}$/.test(kind.trim().toLowerCase())) return "A message kind is lower case letters, digits, _ and ., at most 60 characters.";
  if (rules.length === 0) return "A field map has at least one rule.";
  if (rules.length > 80) return "A field map has at most 80 rules.";
  const seen = new Set<string>();
  for (const [index, rule] of rules.entries()) {
    const row = `Rule ${index + 1}`;
    if (!/^[A-Za-z0-9_]{1,60}(\.[A-Za-z0-9_]{1,60}){0,7}$/.test(rule.path.trim())) return `${row}: a path is names of letters, digits and _ joined by . (for example patient.name.last).`;
    const target = TARGETS.find((item) => item.value === rule.target);
    if (!target) return `${row}: choose the field it fills.`;
    if (seen.has(rule.target)) return `${row}: ${target.label} is filled twice.`;
    seen.add(rule.target);
    const fallback = (rule.default ?? "").trim();
    if (fallback && rule.required) return `${row}: a required field has no default.`;
    if (fallback && target.type !== "text") return `${row}: ${target.label} takes no default.`;
    if (fallback.length > 200) return `${row}: a default is at most 200 characters.`;
  }
  return "";
}

export const addMap = (tenantId: string, connectionId: string, kind: string, rules: Rule[], note: string) => {
  const body: { kind: string; rules: Rule[]; note?: string } = {
    kind: kind.trim().toLowerCase(),
    rules: rules.map((rule) => {
      const sent: Rule = { path: rule.path.trim(), target: rule.target, required: Boolean(rule.required) };
      if (rule.default?.trim()) sent.default = rule.default.trim();
      return sent;
    }),
  };
  if (note.trim()) body.note = note.trim();
  return setup("changing field maps", () => addIntegrationMapApiV1TenantsTenantIdIntegrationsConnectionsConnectionIdMapsPost(tenantId, connectionId, body));
};

/* ---------- messages in ---------- */

/** The message routes take a time, not a day: a day chosen "from" starts at its local
 *  midnight and a day chosen "to" takes the whole day (the route counts both ends). */
export const dayFrom = (day: string | undefined) => (day ? new Date(`${day}T00:00:00`).toISOString() : "");
export const dayTo = (day: string | undefined) => (day ? new Date(`${day}T23:59:59.999`).toISOString() : "");

export interface InboundSearch {
  q?: string;
  status?: string;
  connection_id?: string;
  received_from?: string;
  received_to?: string;
  sort?: string;
  limit?: number;
  offset?: number;
}

type InboundParams = ListIntegrationInboundApiV1TenantsTenantIdIntegrationsMessagesInGetParams;

export const fetchInbound = (tenantId: string, search: InboundSearch = {}): Promise<Page<Inbound>> => {
  const { status, received_from, received_to, ...rest } = search;
  const params = only({ ...rest, received_from: dayFrom(received_from), received_to: dayTo(received_to) }) as InboundParams;
  if (status) params.status = [status as InStatus];
  return see("the messages in", () => listIntegrationInboundApiV1TenantsTenantIdIntegrationsMessagesInGet(tenantId, params)).then((found) => ({ rows: found.messages, total: found.total }));
};

export const fetchInboundMessage = (tenantId: string, id: string) => see("this message", () => getIntegrationInboundApiV1TenantsTenantIdIntegrationsMessagesInMessageIdGet(tenantId, id));

export const retryInbound = (tenantId: string, id: string) => change("retrying messages", () => retryIntegrationInboundApiV1TenantsTenantIdIntegrationsMessagesInMessageIdRetryPost(tenantId, id));

export const rejectInbound = (tenantId: string, id: string, reason: string) =>
  change("rejecting messages", () => rejectIntegrationInboundApiV1TenantsTenantIdIntegrationsMessagesInMessageIdRejectPost(tenantId, id, { reason: reason.trim() }));

/** Resolves a message that needs a person: a contact on file, or a new one. */
export const resolveInbound = (tenantId: string, id: string, choice: { contactId: string } | { create: true }) =>
  change("resolving messages", () =>
    resolveIntegrationInboundApiV1TenantsTenantIdIntegrationsMessagesInMessageIdResolvePost(
      tenantId,
      id,
      "create" in choice ? { create_contact: true } : { contact_id: choice.contactId },
    ),
  );

/* ---------- messages out ---------- */

export interface OutboundSearch {
  q?: string;
  status?: string;
  connection_id?: string;
  created_from?: string;
  created_to?: string;
  sort?: string;
  limit?: number;
  offset?: number;
}

type OutboundParams = ListIntegrationOutboundApiV1TenantsTenantIdIntegrationsMessagesOutGetParams;

export const fetchOutbound = (tenantId: string, search: OutboundSearch = {}): Promise<Page<Outbound>> => {
  const { status, created_from, created_to, ...rest } = search;
  const params = only({ ...rest, created_from: dayFrom(created_from), created_to: dayTo(created_to) }) as OutboundParams;
  if (status) params.status = [status as OutStatus];
  return see("the messages out", () => listIntegrationOutboundApiV1TenantsTenantIdIntegrationsMessagesOutGet(tenantId, params)).then((found) => ({ rows: found.messages, total: found.total }));
};

export const fetchOutboundMessage = (tenantId: string, id: string) => see("this message", () => getIntegrationOutboundApiV1TenantsTenantIdIntegrationsMessagesOutMessageIdGet(tenantId, id));

export const retryOutbound = (tenantId: string, id: string) => change("sending messages again", () => retryIntegrationOutboundApiV1TenantsTenantIdIntegrationsMessagesOutMessageIdRetryPost(tenantId, id));

/* ---------- HL7 feeds ---------- */

/** The HL7 adapter's name on a connection. */
export const HL7_ADAPTER = "hl7";

/** An HL7 connection's settings (integrations `hl7_settings`), each kept as a plain setting
 *  under its name. The secrets (tokens, certificates) stay in the secret store. */
export interface Hl7Setting {
  key: string;
  label: string;
  type: "text" | "number" | "choice";
  options?: Record<string, string>;
  fallback: string;
  hint: string;
}

const YES_NO = { true: "Yes", false: "No" };

export const HL7_SETTINGS: Hl7Setting[] = [
  { key: "transport", label: "How messages are sent", type: "choice", options: { mllp: "MLLP over TCP", https: "HTTPS post" }, fallback: "mllp", hint: "What the partner takes." },
  { key: "host", label: "Partner host", type: "text", fallback: "", hint: "MLLP: the partner's host name or address, without a port." },
  { key: "port", label: "Partner port", type: "number", fallback: "", hint: "MLLP: the partner's port." },
  { key: "tls", label: "Use TLS", type: "choice", options: YES_NO, fallback: "true", hint: "MLLP: encrypted unless the partner's network is private. Certificates are in the secret store." },
  { key: "url", label: "Partner address", type: "text", fallback: "", hint: "HTTPS: the address messages are posted to, starting with https://." },
  { key: "listen_port", label: "Our port for their messages", type: "number", fallback: "", hint: "MLLP: the port the HL7 listener takes this partner's messages on." },
  { key: "time_zone", label: "Partner's time zone", type: "text", fallback: "UTC", hint: "For times sent without an offset, for example America/Chicago." },
  { key: "send_scope", label: "Whose records are sent", type: "choice", options: { linked: "Only patients this partner sent us", all: "Every patient" }, fallback: "linked", hint: "Patients, bookings, results and charges sent out." },
  { key: "confirm_matches", label: "A person confirms a match", type: "choice", options: YES_NO, fallback: "true", hint: "A patient on file matched by name and birth date waits for a person before anything is changed." },
  { key: "update_people", label: "Changes to a patient", type: "choice", options: { linked: "Applied to a patient this partner sent", confirm_each: "A person confirms each one" }, fallback: "linked", hint: "When the partner changes a patient already on file." },
  { key: "resource_id", label: "Book with (resource id)", type: "text", fallback: "", hint: "Left empty, a booking from the partner is a request a person books." },
  { key: "appointment_type_id", label: "Appointment type id", type: "text", fallback: "", hint: "The type a booking from the partner is made as." },
  { key: "appointment_mode", label: "Booking mode", type: "choice", options: { in_person: "In person", delivery: "Delivery", phone: "Phone", video: "Video" }, fallback: "in_person", hint: "" },
  { key: "appointment_minutes", label: "Booking length in minutes", type: "number", fallback: "30", hint: "When the partner does not say." },
  { key: "sending_application", label: "Our application name (MSH-3)", type: "text", fallback: "CONNECT", hint: "" },
  { key: "sending_facility", label: "Our facility name (MSH-4)", type: "text", fallback: "", hint: "" },
  { key: "receiving_application", label: "Their application name (MSH-5)", type: "text", fallback: "", hint: "" },
  { key: "receiving_facility", label: "Their facility name (MSH-6)", type: "text", fallback: "", hint: "" },
  { key: "processing_id", label: "Processing (MSH-11)", type: "choice", options: { P: "Production", T: "Training", D: "Debugging" }, fallback: "P", hint: "" },
];

/** Whether a message's kind is an HL7 one (`hl7.adt.a04`, `hl7.oru.r01`...). */
export const isHl7 = (kind: string) => kind.startsWith("hl7.");

/** An acknowledgement (`MSA-1`): `in` a partner sent for a message out, `out` the client
 *  sent for a message in. */
export type Ack = IntegrationAckModel;
export type RawAck = IntegrationRawAckModel;
export type RawMessage = IntegrationRawMessage;

export const ACK_CODE: Record<string, string> = {
  AA: "Accepted",
  CA: "Accepted",
  AE: "Error",
  CE: "Error",
  AR: "Refused",
  CR: "Refused",
};

/** A message row or detail with its acknowledgement code. */
export const ackOf = (row: object): string => ("ack_code" in row && typeof row.ack_code === "string" ? row.ack_code : "");
export const acksOf = (detail: object): Ack[] => ("acks" in detail && Array.isArray(detail.acks) ? (detail.acks as Ack[]) : []);

const base = (tenantId: string) => `/tenants/${tenantId}/integrations`;

/** The message's text and each acknowledgement's, for a person allowed to see them. */
export const fetchRaw = (tenantId: string, direction: "in" | "out", id: string) =>
  guarded("integrations.raw.see", "the message as it was sent", () => apiCall<RawMessage>(`${base(tenantId)}/messages/${direction}/${id}/raw`));

export const RESULT_STATUS: Record<string, string> = { preliminary: "Preliminary", final: "Final", corrected: "Corrected", cancelled: "Cancelled" };
export const FLAG: Record<string, string> = { H: "High", HH: "Critically high", L: "Low", LL: "Critically low", A: "Abnormal", AA: "Critically abnormal", N: "Normal" };

export type Observation = IntegrationObservationModel;
export type Result = IntegrationResultModel;
export type ResultInput = Omit<IntegrationResultBody, "observations"> & { observations: Observation[] };

export const fetchResults = (tenantId: string, contactId: string, limit = 50, offset = 0): Promise<Page<Result>> =>
  guarded("integrations.results.see", "this patient's results", () =>
    apiCall<{ results: Result[]; total: number }>(`${base(tenantId)}/contacts/${contactId}/results?limit=${limit}&offset=${offset}`),
  ).then((found) => ({ rows: found.results, total: found.total }));

/** Why a typed result cannot be saved, or "" when it can. The API checks again. */
export function resultProblem(input: ResultInput): string {
  if (!input.test_name.trim()) return "Give the test's name.";
  if (input.observations.length === 0) return "Add at least one value.";
  for (const [index, item] of input.observations.entries()) {
    if (!item.name.trim() || !item.value.trim()) return `Value ${index + 1}: give what was measured and the value.`;
  }
  return "";
}

export const addResult = (tenantId: string, contactId: string, input: ResultInput) => {
  const body: ResultInput = {
    test_name: input.test_name.trim(),
    test_code: (input.test_code ?? "").trim(),
    status: input.status ?? "final",
    observations: input.observations.map((item) => ({ ...item, name: item.name.trim(), value: item.value.trim() })),
    notes: (input.notes ?? []).map((note) => note.trim()).filter(Boolean),
  };
  if (input.observed_at) body.observed_at = input.observed_at;
  if (input.replaces_id) body.replaces_id = input.replaces_id;
  return guarded("integrations.results.change", "typing results", () => apiCall<Result>(`${base(tenantId)}/contacts/${contactId}/results`, { method: "POST", body }));
};

/* ---------- words ---------- */

/** "Received to Needs a person". */
export const moveText = (move: Move, labels: Record<string, string>) =>
  [move.from_status ? (labels[move.from_status] ?? move.from_status) : "", labels[move.to_status] ?? move.to_status].filter(Boolean).join(" to ");

/** Whether the API gave this caller a payload to look at. */
export const hasPayload = (payload: Record<string, unknown> | null | undefined) => Boolean(payload && Object.keys(payload).length > 0);

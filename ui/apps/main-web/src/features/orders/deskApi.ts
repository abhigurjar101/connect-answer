/**
 * The order desk (t_0079): buckets, duplicates, owner and warehouse, bulk fields, the
 * soft delete of a draft, line prices, the change history, calls, confirmations, notes and
 * their rules, custom fields, the delivery address, the patient's share, the AI summary,
 * and the desk settings. Hand-written calls with local types: the generated client does not
 * have these routes yet.
 */
import { guarded } from "../../lib/access";
import { api, apiCall, ApiError } from "../../lib/api";
import type { Order } from "./api";

const base = (tenantId: string) => `/tenants/${tenantId}/orders`;
const json = (body: unknown) => ({ method: "POST" as const, body });
const put = (body: unknown) => ({ method: "PUT" as const, body });

/* ---------- buckets ---------- */

export interface BucketFilter {
  statuses: string[];
  order_types: string[];
  branch_id: string | null;
  assignee_id: string | null;
  unassigned: boolean;
  owner_id: string | null;
  warehouse_id: string | null;
  approval: string;
  purpose: string;
}

export const noFilter: BucketFilter = {
  statuses: [],
  order_types: [],
  branch_id: null,
  assignee_id: null,
  unassigned: false,
  owner_id: null,
  warehouse_id: null,
  approval: "",
  purpose: "",
};

export interface Bucket {
  id: string;
  name: string;
  filters: BucketFilter;
  position: number;
  count: number;
  updated_at: string;
}

export const fetchBuckets = (tenantId: string) => apiCall<{ buckets: Bucket[] }>(`${base(tenantId)}/buckets`).then((found) => found.buckets);

export const addBucket = (tenantId: string, name: string, filters: BucketFilter) =>
  apiCall<{ buckets: Bucket[] }>(`${base(tenantId)}/buckets`, json({ name, filters })).then((found) => found.buckets);

export const saveBucket = (tenantId: string, id: string, name: string, filters: BucketFilter, position?: number) =>
  apiCall<{ buckets: Bucket[] }>(`${base(tenantId)}/buckets/${id}`, put({ name, filters, position: position ?? null })).then((found) => found.buckets);

export const removeBucket = (tenantId: string, id: string) =>
  apiCall<{ buckets: Bucket[] }>(`${base(tenantId)}/buckets/${id}`, { method: "DELETE" }).then((found) => found.buckets);

export const fetchBucketOrders = (tenantId: string, id: string, offset = 0, limit = 50) =>
  apiCall<{ bucket: Bucket; orders: Order[]; total: number }>(`${base(tenantId)}/buckets/${id}/orders?limit=${limit}&offset=${offset}`);

/* ---------- duplicates, owner, warehouse, bulk, delete, prices ---------- */

export function fetchDuplicates(tenantId: string, contactId: string, orderType: string, leaveOut?: string): Promise<Order[]> {
  const query = new URLSearchParams({ contact_id: contactId, order_type: orderType });
  if (leaveOut) query.set("leave_out", leaveOut);
  return apiCall<{ orders: Order[] }>(`${base(tenantId)}/duplicates?${query.toString()}`).then((found) => found.orders);
}

/** Asks the person to confirm when the contact already has an open order of the type.
 *  True: go on and make the order. */
export async function confirmNoDuplicate(tenantId: string, contactId: string, orderType: string, leaveOut?: string): Promise<boolean> {
  if (!contactId || !orderType) return true;
  const found = await fetchDuplicates(tenantId, contactId, orderType, leaveOut);
  if (found.length === 0) return true;
  const numbers = found.map((order) => order.number).join(", ");
  return window.confirm(`This contact already has an open order of this type (${numbers}). Make another one anyway?`);
}

export const setOwner = (tenantId: string, orderId: string, ownerId: string | null) =>
  apiCall<Order>(`${base(tenantId)}/${orderId}/owner`, put({ owner_id: ownerId }));

export const setWarehouse = (tenantId: string, orderId: string, warehouseId: string | null) =>
  apiCall<Order>(`${base(tenantId)}/${orderId}/warehouse`, put({ warehouse_id: warehouseId }));

export type BulkField = "assignee_id" | "owner_id" | "warehouse_id" | "branch_id" | "needed_date";

export interface BulkFieldsInput {
  order_ids: string[];
  set_fields: BulkField[];
  assignee_id?: string | null;
  owner_id?: string | null;
  warehouse_id?: string | null;
  branch_id?: string | null;
  needed_date?: string;
}

export interface BulkFieldResult {
  order_id: string;
  number: string;
  done: boolean;
  message: string;
}

export const bulkFields = (tenantId: string, input: BulkFieldsInput) =>
  apiCall<{ results: BulkFieldResult[]; done: number; refused: number }>(`${base(tenantId)}/bulk/fields`, json(input));

export const deleteDraft = (tenantId: string, orderId: string, reason: string) => apiCall<Order>(`${base(tenantId)}/${orderId}/delete`, json({ reason }));

export const priceLines = (tenantId: string, orderId: string, again = false) => apiCall<Order>(`${base(tenantId)}/${orderId}/lines/price`, json({ again }));

/* ---------- change history ---------- */

export interface FieldChange {
  id: string;
  at: string;
  field: string;
  label: string;
  before: string;
  after: string;
  by_user: string | null;
  by_module: string;
}

export const fetchChanges = (tenantId: string, orderId: string, offset = 0) =>
  apiCall<{ changes: FieldChange[]; total: number }>(`${base(tenantId)}/${orderId}/changes?limit=100&offset=${offset}`);

/* ---------- calls ---------- */

export interface OrderCall {
  id: string;
  order_id: string;
  user_id: string;
  started_at: string;
  ended_at: string | null;
  seconds: number | null;
  direction: "in" | "out";
  note: string;
}

export interface CallLog {
  calls: OrderCall[];
  total_seconds: number;
  running: OrderCall | null;
}

export const fetchCalls = (tenantId: string, orderId: string) => apiCall<CallLog>(`${base(tenantId)}/${orderId}/calls`);
export const startCall = (tenantId: string, orderId: string, direction: "in" | "out", note = "") =>
  apiCall<CallLog>(`${base(tenantId)}/${orderId}/calls/start`, json({ direction, note }));
export const stopCall = (tenantId: string, orderId: string, note = "") => apiCall<CallLog>(`${base(tenantId)}/${orderId}/calls/stop`, json({ note }));

/** Whole seconds as "1 h 4 min", "4 min 10 s" or "10 s". */
export function lengthText(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "Running";
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const rest = seconds % 60;
  if (hours) return `${hours} h ${minutes} min`;
  if (minutes) return `${minutes} min ${rest} s`;
  return `${rest} s`;
}

/* ---------- confirmations ---------- */

export interface Confirmation {
  id: string;
  kind: string;
  channel: string;
  status: string;
  problem: string;
  message_id: string | null;
  sent_by: string | null;
  sent_at: string;
}

export interface Confirmations {
  kinds: { kind: string; label: string }[];
  confirmations: Confirmation[];
}

export const fetchConfirmations = (tenantId: string, orderId: string) => apiCall<Confirmations>(`${base(tenantId)}/${orderId}/confirmations`);
export const sendConfirmation = (tenantId: string, orderId: string, kind: string, channel: "" | "text" | "email") =>
  apiCall<Confirmations>(`${base(tenantId)}/${orderId}/confirmations`, json({ kind, channel }));
/** Downloads a confirmation as a PDF, which `apiCall` cannot read as JSON. */
export async function downloadConfirmation(tenantId: string, orderId: string, id: string, fileName: string): Promise<void> {
  const response = await fetch(api.url(`${base(tenantId)}/${orderId}/confirmations/${id}/download`), {
    credentials: "include",
    headers: { accept: "application/pdf" },
  });
  if (!response.ok) throw new ApiError(response.status, "confirmation", "The confirmation could not be downloaded. Try again.");
  const url = URL.createObjectURL(await response.blob());
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = fileName;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/* ---------- notes ---------- */

export interface OrderNote {
  id: string;
  kind: string;
  reason: string;
  severity: string;
  text: string;
  state: string;
  created_by: string;
  created_at: string;
  closed_at: string | null;
  closed_by: string | null;
  source: string;
}

export interface NoteRule {
  order_type: string;
  note_type: string;
  reasons: string[];
  reason_required: boolean;
}

export interface OrderNotes {
  open: OrderNote[];
  closed: OrderNote[];
  rules: NoteRule[];
}

export const fetchNotes = (tenantId: string, orderId: string) => apiCall<OrderNotes>(`${base(tenantId)}/${orderId}/notes`);
export const addNote = (tenantId: string, orderId: string, note: { kind: string; reason: string; text: string }) =>
  apiCall<OrderNotes>(`${base(tenantId)}/${orderId}/notes`, json(note));
export const closeNote = (tenantId: string, orderId: string, noteId: string) => apiCall<OrderNotes>(`${base(tenantId)}/${orderId}/notes/${noteId}/close`, json({}));

export const fetchNoteRules = (tenantId: string) => apiCall<{ rules: NoteRule[] }>(`${base(tenantId)}/note-rules`).then((found) => found.rules);
export const saveNoteRules = (tenantId: string, orderType: string, rules: Omit<NoteRule, "order_type">[]) =>
  apiCall<{ rules: NoteRule[] }>(`${base(tenantId)}/note-rules`, put({ order_type: orderType, rules })).then((found) => found.rules);

/* ---------- custom fields ---------- */

export type FieldKind = "text" | "number" | "date" | "yes_no" | "choice";

export const FIELD_KINDS: { value: FieldKind; label: string }[] = [
  { value: "text", label: "Text" },
  { value: "number", label: "Number" },
  { value: "date", label: "Date" },
  { value: "yes_no", label: "Yes or no" },
  { value: "choice", label: "Choice" },
];

export interface CustomField {
  key: string;
  label: string;
  kind: FieldKind;
  kind_label: string;
  choices: string[];
  order_type: string;
  required: boolean;
  position: number;
  active: boolean;
}

export interface CustomValues {
  fields: CustomField[];
  values: Record<string, string>;
  missing: string[];
}

export const fetchCustomFields = (tenantId: string) => apiCall<{ fields: CustomField[] }>(`${base(tenantId)}/custom-fields`).then((found) => found.fields);
export const saveCustomField = (tenantId: string, field: Omit<CustomField, "kind_label">) =>
  apiCall<{ fields: CustomField[] }>(`${base(tenantId)}/custom-fields/${encodeURIComponent(field.key)}`, put(field)).then((found) => found.fields);
export const fetchCustomValues = (tenantId: string, orderId: string) => apiCall<CustomValues>(`${base(tenantId)}/${orderId}/custom-fields`);
export const saveCustomValues = (tenantId: string, orderId: string, values: Record<string, string>) =>
  apiCall<CustomValues>(`${base(tenantId)}/${orderId}/custom-fields`, put({ values }));

/* ---------- delivery address, estimate, summary, settings ---------- */

export interface DeliveryAddress {
  options: { key: string; label: string; text: string }[];
  chosen_label: string;
  chosen_address: string;
  chosen_by: string | null;
  chosen_at: string | null;
}

export const fetchDeliveryAddress = (tenantId: string, orderId: string) => apiCall<DeliveryAddress>(`${base(tenantId)}/${orderId}/delivery-address`);
export const chooseDeliveryAddress = (tenantId: string, orderId: string, key: string) =>
  apiCall<DeliveryAddress>(`${base(tenantId)}/${orderId}/delivery-address`, put({ key }));

/* ---------- a tracking number entered by hand ---------- */

/** A parcel shipped outside the app: its carrier and tracking number. It is tracked like
 *  any other shipment of the order. */
export const addTracking = (
  tenantId: string,
  orderId: string,
  body: { carrier: string; tracking_number: string; service?: string; ship_to: { name: string; line1: string; line2?: string; city: string; state: string; postal_code: string; phone?: string } },
) => guarded("orders.shipments.change", "adding tracking numbers", () => apiCall<{ id: string; tracking_number: string }>(`${base(tenantId)}/${orderId}/shipments/tracking`, json(body)));

/* ---------- working details ---------- */

/** The order's working details by name (`billing_setup_date`, `technician_id`, `stat`,
 *  `scheduling_instructions`, ...) and each item's details by item id. Only the names in
 *  `fields` and `item_fields` are kept; an empty value removes one. */
export interface OrderDetailField {
  key: string;
  label: string;
  kind: "text" | "long_text" | "date" | "number" | "yes_no" | "choice" | "ref";
  choices: string[];
}

export interface OrderDetails {
  values: Record<string, string>;
  items: Record<string, Record<string, string>>;
  fields: OrderDetailField[];
  item_fields: OrderDetailField[];
  updated_at: string | null;
  updated_by: string | null;
}

export const fetchDetails = (tenantId: string, orderId: string) => apiCall<OrderDetails>(`${base(tenantId)}/${orderId}/details`);
export const saveDetails = (tenantId: string, orderId: string, values: Record<string, string>, items: Record<string, Record<string, string>> = {}) =>
  apiCall<OrderDetails>(`${base(tenantId)}/${orderId}/details`, put({ values, items }));

export interface ShareEstimate {
  id: string;
  made_at: string;
  allowed_cents: number;
  patient_cents: number;
  payer_cents: number;
  payer_id: string;
  lines: { code: string; allowed_cents: number | null; patient_cents: number | null }[];
  steps: string[];
}

export const fetchEstimate = (tenantId: string, orderId: string) =>
  apiCall<{ estimate: ShareEstimate | null }>(`${base(tenantId)}/${orderId}/estimate`).then((found) => found.estimate);
export const makeEstimate = (tenantId: string, orderId: string) =>
  apiCall<{ estimate: ShareEstimate | null }>(`${base(tenantId)}/${orderId}/estimate`, json({})).then((found) => found.estimate);

export const summarize = (tenantId: string, orderId: string) => apiCall<{ summary: string }>(`${base(tenantId)}/${orderId}/summary`, json({})).then((found) => found.summary);

export interface DeskSettings {
  start_claim_on_completion: boolean;
  price_new_lines: boolean;
  system_notes: boolean;
  updated_at?: string | null;
}

export const fetchDeskSettings = (tenantId: string) => apiCall<DeskSettings>(`${base(tenantId)}/desk-settings`);
export const saveDeskSettings = (tenantId: string, settings: DeskSettings) => apiCall<DeskSettings>(`${base(tenantId)}/desk-settings`, put(settings));

/* ---------- edit locks ---------- */

export type LockKind = "order" | "contact";

export interface EditLock {
  record_type: LockKind;
  record_id: string;
  held: boolean;
  mine: boolean;
  held_by: string | null;
  acquired_at: string | null;
  expires_at: string | null;
  taken_from: string | null;
  lock_seconds: number;
  heartbeat_seconds: number;
}

const lockPath = (tenantId: string, kind: LockKind, id: string) => `/tenants/${tenantId}/locks/${kind}/${id}`;

export const takeLock = (tenantId: string, kind: LockKind, id: string) => apiCall<EditLock>(lockPath(tenantId, kind, id), json({}));
export const keepLock = (tenantId: string, kind: LockKind, id: string) => apiCall<EditLock>(`${lockPath(tenantId, kind, id)}/heartbeat`, json({}));
export const releaseLock = (tenantId: string, kind: LockKind, id: string) => apiCall<EditLock>(lockPath(tenantId, kind, id), { method: "DELETE" });
export const takeOverLock = (tenantId: string, kind: LockKind, id: string) => apiCall<EditLock>(`${lockPath(tenantId, kind, id)}/take-over`, json({}));

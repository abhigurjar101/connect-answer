import { guarded } from "../../lib/access";
import { apiCall } from "../../lib/api";

/** Organizing work: comments on notes, reasons per note type, today counts, buckets,
 *  queues and shifts, the hand-out record, settings and reminders. */

const see = <T>(what: string, call: () => Promise<T>) => guarded("workqueue.see", what, call);
const change = <T>(what: string, call: () => Promise<T>) => guarded("workqueue.change", what, call);
const base = (tenantId: string) => `/tenants/${tenantId}/workqueue`;

export interface NoteComment {
  id: string;
  note_id: string;
  text: string;
  created_by: string;
  created_at: string;
}

export interface TaskCounts {
  due_today: number;
  overdue: number;
  open: number;
}

export interface WorkSettings {
  enforce_buckets: boolean;
  reminders_on: boolean;
  remind_hours_before: number;
  email_reminders: boolean;
}

export type AssignRule = "round_robin" | "fewest_open";
export const ASSIGN_RULE: Record<AssignRule, string> = { round_robin: "By turn", fewest_open: "Whoever has the fewest open" };

export interface WorkQueueDef {
  id: string;
  key: string;
  name: string;
  rule: AssignRule;
  rule_label: string;
  manager_id: string | null;
  active: boolean;
  on_shift_now: string[];
}

export interface ShiftDef {
  id: string;
  queue_id: string;
  name: string;
  days: number[];
  starts: string;
  ends: string;
  time_zone: string;
  branch_id: string | null;
  members: string[];
  active: boolean;
}

export type ShiftInput = Omit<ShiftDef, "id">;
export type QueueInput = Pick<WorkQueueDef, "key" | "name" | "rule" | "manager_id" | "active">;

export interface Assignment {
  id: string;
  queue_key: string;
  target_type: "task" | "item";
  target_id: string;
  assigned_to: string | null;
  rule: string;
  reason: string;
  at: string;
  by: string | null;
}

export interface Reminder {
  id: string;
  task_id: string;
  kind: "due_soon" | "overdue";
  due_on: string;
  title: string;
  created_at: string;
  read_at: string | null;
  snoozed_until: string | null;
}

export const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export const fetchComments = (tenantId: string, noteId: string) =>
  see("the comments", () => apiCall<{ comments: NoteComment[] }>(`${base(tenantId)}/notes/${noteId}/comments`)).then((found) => found.comments);

export const addComment = (tenantId: string, noteId: string, text: string) =>
  change("commenting on notes", () => apiCall<NoteComment>(`${base(tenantId)}/notes/${noteId}/comments`, { method: "POST", body: { text } }));

export const fetchReasonLinks = (tenantId: string) =>
  see("the reasons per note type", () => apiCall<{ links: Record<string, string[]> }>(`${base(tenantId)}/reason-links`)).then((found) => found.links);

export const saveReasonLinks = (tenantId: string, noteType: string, reasons: string[]) =>
  change("setting reasons", () =>
    apiCall<{ links: Record<string, string[]> }>(`${base(tenantId)}/reason-links`, { method: "PUT", body: { note_type: noteType, reasons } }),
  ).then((found) => found.links);

export const fetchCounts = (tenantId: string) => see("your task counts", () => apiCall<TaskCounts>(`${base(tenantId)}/counts`));

export const fetchMyBuckets = (tenantId: string) =>
  see("your buckets", () => apiCall<{ buckets: string[] }>(`${base(tenantId)}/buckets/mine`)).then((found) => found.buckets);

export const fetchAllBuckets = (tenantId: string) =>
  see("the buckets", () => apiCall<{ people: { user_id: string; buckets: string[] }[] }>(`${base(tenantId)}/buckets`)).then((found) => found.people);

export const saveBuckets = (tenantId: string, userId: string, buckets: string[]) =>
  change("giving buckets", () => apiCall<{ buckets: string[] }>(`${base(tenantId)}/buckets/${userId}`, { method: "PUT", body: { buckets } }));

export const fetchWorkSettings = (tenantId: string) => see("the work settings", () => apiCall<WorkSettings>(`${base(tenantId)}/settings`));

export const saveWorkSettings = (tenantId: string, settings: WorkSettings) =>
  change("changing the work settings", () => apiCall<WorkSettings>(`${base(tenantId)}/settings`, { method: "PUT", body: settings }));

export const fetchQueues = (tenantId: string) =>
  see("the queues", () => apiCall<{ queues: WorkQueueDef[] }>(`${base(tenantId)}/queues`)).then((found) => found.queues);

export const saveQueue = (tenantId: string, id: string | null, queue: QueueInput) =>
  change("changing queues", () =>
    apiCall<WorkQueueDef>(id ? `${base(tenantId)}/queues/${id}` : `${base(tenantId)}/queues`, { method: id ? "PUT" : "POST", body: queue }),
  );

export const fetchShifts = (tenantId: string, queueId?: string) =>
  see("the shifts", () => apiCall<{ shifts: ShiftDef[] }>(`${base(tenantId)}/shifts${queueId ? `?queue_id=${queueId}` : ""}`)).then((found) => found.shifts);

export const saveShift = (tenantId: string, id: string | null, shift: ShiftInput) =>
  change("changing shifts", () =>
    apiCall<ShiftDef>(id ? `${base(tenantId)}/shifts/${id}` : `${base(tenantId)}/shifts`, { method: id ? "PUT" : "POST", body: shift }),
  );

export const fetchAssignments = (tenantId: string, search: { queue_key?: string; limit?: number; offset?: number }) => {
  const query = new URLSearchParams();
  if (search.queue_key) query.set("queue_key", search.queue_key);
  if (search.limit) query.set("limit", String(search.limit));
  if (search.offset) query.set("offset", String(search.offset));
  return see("the hand-out record", () => apiCall<{ assignments: Assignment[]; total: number }>(`${base(tenantId)}/assignments?${query.toString()}`)).then((found) => ({
    rows: found.assignments,
    total: found.total,
  }));
};

export const fetchReminders = (tenantId: string) =>
  see("your reminders", () => apiCall<{ reminders: Reminder[] }>(`${base(tenantId)}/reminders`)).then((found) => found.reminders);

export const readReminder = (tenantId: string, id: string) => change("reminders", () => apiCall<Reminder>(`${base(tenantId)}/reminders/${id}/read`, { method: "POST" }));

export const snoozeReminder = (tenantId: string, id: string, hours: number) =>
  change("reminders", () => apiCall<Reminder>(`${base(tenantId)}/reminders/${id}/snooze`, { method: "POST", body: { hours } }));

/** A bucket in words: "Order type: CPAP". */
export function bucketText(bucket: string): string {
  const [kind, ...rest] = bucket.split(":");
  const value = rest.join(":");
  const label: Record<string, string> = { record: "Record type", order_type: "Order type", branch: "Branch", queue: "Queue", tag: "Tag" };
  return `${label[kind ?? ""] ?? kind}: ${value}`;
}

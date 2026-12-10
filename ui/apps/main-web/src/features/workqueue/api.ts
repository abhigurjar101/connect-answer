import {
  addWorkNoteApiV1TenantsTenantIdWorkqueueNotesPost,
  addWorkTaskApiV1TenantsTenantIdWorkqueueTasksPost,
  assignWorkTaskApiV1TenantsTenantIdWorkqueueTasksTaskIdAssignPost,
  cancelWorkTaskApiV1TenantsTenantIdWorkqueueTasksTaskIdCancelPost,
  changeWorkTaskApiV1TenantsTenantIdWorkqueueTasksTaskIdPut,
  closeWorkItemApiV1TenantsTenantIdWorkqueueItemsItemIdClosePost,
  completeWorkTaskApiV1TenantsTenantIdWorkqueueTasksTaskIdCompletePost,
  correctWorkNoteApiV1TenantsTenantIdWorkqueueNotesNoteIdPut,
  getWorkTaskHistoryApiV1TenantsTenantIdWorkqueueTasksTaskIdHistoryGet,
  listWorkItemsApiV1TenantsTenantIdWorkqueueItemsGet,
  listWorkNotesApiV1TenantsTenantIdWorkqueueNotesGet,
  listWorkTasksApiV1TenantsTenantIdWorkqueueTasksGet,
  markWorkItemSeenApiV1TenantsTenantIdWorkqueueItemsItemIdSeenPost,
  pinWorkNoteApiV1TenantsTenantIdWorkqueueNotesNoteIdPinPost,
  respondToWorkItemApiV1TenantsTenantIdWorkqueueItemsItemIdRespondPost,
  reopenWorkTaskApiV1TenantsTenantIdWorkqueueTasksTaskIdReopenPost,
  unpinWorkNoteApiV1TenantsTenantIdWorkqueueNotesNoteIdUnpinPost,
  type WorkItemCountsModel,
  type WorkItemModel,
  type WorkNoteModel,
  type WorkTaskEventModel,
  type WorkTaskModel,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { apiCall } from "../../lib/api";
import { only, type Page } from "../records/hooks";

/** The work queue's calls: "Needs you" items, tasks and notes on any record. */

export type WorkItem = WorkItemModel & { choices?: { key: string; label: string }[]; bucket?: string };
/** A task. `assigned_team_id` is the team it was given to; anyone in that team may take it. */
export type WorkTask = WorkTaskModel & { assigned_team_id?: string | null };
export type WorkNote = WorkNoteModel;
export type TaskEvent = WorkTaskEventModel;
export type Priority = "low" | "normal" | "high" | "urgent";
export type TaskView = "all" | "mine" | "unassigned" | "overdue" | "teams";
/** The extra list filters: only my buckets, only due today. */
export interface TaskExtras {
  my_buckets?: boolean;
  due_today?: boolean;
}

/** An active team by name. `mine`: the person signed in is in it. */
export interface TeamChoice {
  id: string;
  name: string;
  mine: boolean;
}

export const PRIORITY: Record<Priority, string> = { low: "Low", normal: "Normal", high: "High", urgent: "Urgent" };
export const TASK_STATUS: Record<string, string> = { open: "Open", done: "Done", cancelled: "Cancelled" };

const see = <T>(what: string, call: () => Promise<T>) => guarded("workqueue.see", what, call);
const change = <T>(what: string, call: () => Promise<T>) => guarded("workqueue.change", what, call);

export type ItemView = "all" | "mine";
export type ItemAction = "approve" | "reject" | "answer" | "review";

/** The buttons an item that asks something shows, in this order. */
export const ITEM_ACTION: Record<ItemAction, string> = { approve: "Approve", reject: "Reject", answer: "Answer", review: "Mark reviewed" };

export const fetchItems = (
  tenantId: string,
  search: { kind?: string; severity?: string; view?: ItemView; raised_by?: string; my_buckets?: boolean; limit?: number; offset?: number },
): Promise<Page<WorkItem> & { counts: WorkItemCountsModel }> =>
  see("the Needs you items", () =>
    listWorkItemsApiV1TenantsTenantIdWorkqueueItemsGet(tenantId, only({ ...search }) as Parameters<typeof listWorkItemsApiV1TenantsTenantIdWorkqueueItemsGet>[1]),
  ).then((found) => ({
    rows: found.items,
    total: found.total,
    counts: found.counts,
  }));

export const closeItem = (tenantId: string, id: string, resolution: string) =>
  change("closing items", () => closeWorkItemApiV1TenantsTenantIdWorkqueueItemsItemIdClosePost(tenantId, id, { resolution }));

/** Approve, reject, answer or review an item that asks for it. A reject needs a reason and an answer needs text. */
export const respondItem = (tenantId: string, id: string, action: ItemAction, answer = "") =>
  change("answering items", () => respondToWorkItemApiV1TenantsTenantIdWorkqueueItemsItemIdRespondPost(tenantId, id, { action, answer }));

export const markSeen = (tenantId: string, id: string) => change("marking items seen", () => markWorkItemSeenApiV1TenantsTenantIdWorkqueueItemsItemIdSeenPost(tenantId, id));

export interface TaskSearch extends TaskExtras {
  view?: TaskView;
  record_type?: string;
  record_id?: string;
  status?: string;
  limit?: number;
  offset?: number;
}

export const fetchTasks = (tenantId: string, search: TaskSearch): Promise<Page<WorkTask>> =>
  see("the tasks", () =>
    listWorkTasksApiV1TenantsTenantIdWorkqueueTasksGet(tenantId, only({ ...search }) as Parameters<typeof listWorkTasksApiV1TenantsTenantIdWorkqueueTasksGet>[1]),
  ).then((found) => ({ rows: found.tasks, total: found.total }));

export interface NewTask {
  title: string;
  record_type: string;
  record_id: string;
  due_on?: string;
  priority?: Priority;
  assigned_to?: string | null;
  assigned_team_id?: string | null;
}

export const addTask = (tenantId: string, task: NewTask) => {
  // A variable, not a literal: the generated body type gains assigned_team_id when the
  // contracts are regenerated.
  const body: Parameters<typeof addWorkTaskApiV1TenantsTenantIdWorkqueueTasksPost>[1] = task;
  return change("adding tasks", () => addWorkTaskApiV1TenantsTenantIdWorkqueueTasksPost(tenantId, body));
};

/** The active teams work can be given to, the person's own first. */
export const fetchTeamChoices = (tenantId: string) =>
  see("the teams", () => apiCall<TeamChoice[]>(`/tenants/${tenantId}/team-choices`));

/** Give the task to a team, or take the team off it with null. */
export const giveTaskToTeam = (tenantId: string, id: string, teamId: string | null) =>
  change("giving tasks to a team", () =>
    apiCall<WorkTask>(`/tenants/${tenantId}/workqueue/tasks/${id}/team`, { method: "POST", body: { team_id: teamId } }),
  );

export const saveTask = (tenantId: string, id: string, task: { title: string; due_on?: string; priority?: Priority }) =>
  change("changing tasks", () => changeWorkTaskApiV1TenantsTenantIdWorkqueueTasksTaskIdPut(tenantId, id, task));

export const assignTask = (tenantId: string, id: string, userId: string | null) =>
  change("assigning tasks", () => assignWorkTaskApiV1TenantsTenantIdWorkqueueTasksTaskIdAssignPost(tenantId, id, { assigned_to: userId }));

export const completeTask = (tenantId: string, id: string) => change("completing tasks", () => completeWorkTaskApiV1TenantsTenantIdWorkqueueTasksTaskIdCompletePost(tenantId, id));

export const cancelTask = (tenantId: string, id: string, reason: string) =>
  change("cancelling tasks", () => cancelWorkTaskApiV1TenantsTenantIdWorkqueueTasksTaskIdCancelPost(tenantId, id, { reason }));

export const reopenTask = (tenantId: string, id: string, reason: string) =>
  change("reopening tasks", () => reopenWorkTaskApiV1TenantsTenantIdWorkqueueTasksTaskIdReopenPost(tenantId, id, { reason }));

export const fetchTaskHistory = (tenantId: string, id: string) =>
  see("the task's history", () => getWorkTaskHistoryApiV1TenantsTenantIdWorkqueueTasksTaskIdHistoryGet(tenantId, id)).then((found) => found.events);

export const fetchNotes = (tenantId: string, search: { record_type: string; record_id: string; limit?: number; offset?: number }): Promise<Page<WorkNote>> =>
  see("the notes", () =>
    listWorkNotesApiV1TenantsTenantIdWorkqueueNotesGet(tenantId, {
      record_type: search.record_type,
      record_id: search.record_id,
      ...only({ limit: search.limit, offset: search.offset }),
    }),
  ).then((found) => ({ rows: found.notes, total: found.total }));

export const addNote = (
  tenantId: string,
  note: { record_type: string; record_id: string; text: string; pinned?: boolean; kind?: string; reason?: string; severity?: string; assigned_to?: string | null },
) =>
  change("writing notes", () => addWorkNoteApiV1TenantsTenantIdWorkqueueNotesPost(tenantId, note));

/** Corrects a note's words. */
export const correctNote = (tenantId: string, id: string, text: string) =>
  change("correcting notes", () => correctWorkNoteApiV1TenantsTenantIdWorkqueueNotesNoteIdPut(tenantId, id, { text }));

export const setPinned = (tenantId: string, id: string, pinned: boolean) =>
  change(pinned ? "pinning notes" : "unpinning notes", () =>
    pinned ? pinWorkNoteApiV1TenantsTenantIdWorkqueueNotesNoteIdPinPost(tenantId, id) : unpinWorkNoteApiV1TenantsTenantIdWorkqueueNotesNoteIdUnpinPost(tenantId, id),
  );

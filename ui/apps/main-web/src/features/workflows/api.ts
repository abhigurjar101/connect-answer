import { ApiError } from "@connect/api-client";
import {
  addWorkflowDraftApiV1TenantsTenantIdWorkflowsDefinitionsPost,
  approveWorkflowApiV1TenantsTenantIdWorkflowsDefinitionsDefinitionIdApprovePost,
  changeWorkflowDraftApiV1TenantsTenantIdWorkflowsDefinitionsDefinitionIdPut,
  freezeWorkflowInstanceApiV1TenantsTenantIdWorkflowsInstancesInstanceIdFreezePost,
  getCurrentWorkflowApiV1TenantsTenantIdWorkflowsDefinitionsCurrentGet,
  getWorkflowDefinitionApiV1TenantsTenantIdWorkflowsDefinitionsDefinitionIdGet,
  getWorkflowDefinitionHistoryApiV1TenantsTenantIdWorkflowsDefinitionsDefinitionIdHistoryGet,
  getWorkflowInstanceApiV1TenantsTenantIdWorkflowsInstancesInstanceIdGet,
  getWorkflowInstanceHistoryApiV1TenantsTenantIdWorkflowsInstancesInstanceIdHistoryGet,
  getWorkflowInstanceOfRecordApiV1TenantsTenantIdWorkflowsInstancesByRecordGet,
  listWorkflowDefinitionsApiV1TenantsTenantIdWorkflowsDefinitionsGet,
  listWorkflowInstancesApiV1TenantsTenantIdWorkflowsInstancesGet,
  listWorkflowKindsApiV1TenantsTenantIdWorkflowsKindsGet,
  listWorkflowVersionsApiV1TenantsTenantIdWorkflowsDefinitionsDefinitionIdVersionsGet,
  moveWorkflowInstanceApiV1TenantsTenantIdWorkflowsInstancesInstanceIdMovePost,
  retireWorkflowApiV1TenantsTenantIdWorkflowsDefinitionsDefinitionIdRetirePost,
  restoreWorkflowVersionApiV1TenantsTenantIdWorkflowsDefinitionsDefinitionIdRestorePost,
  rollBackWorkflowApiV1TenantsTenantIdWorkflowsDefinitionsDefinitionIdRollbackPost,
  unfreezeWorkflowInstanceApiV1TenantsTenantIdWorkflowsInstancesInstanceIdUnfreezePost,
  addWorkflowStageRuleApiV1TenantsTenantIdWorkflowsStageRulesPost,
  cancelWorkflowRunApiV1TenantsTenantIdWorkflowsRunsInstanceIdCancelPost,
  changeWorkflowStageRuleApiV1TenantsTenantIdWorkflowsStageRulesRuleIdPut,
  getWorkflowRunApiV1TenantsTenantIdWorkflowsRunsInstanceIdGet,
  getWorkflowStageRuleHistoryApiV1TenantsTenantIdWorkflowsStageRulesRuleIdHistoryGet,
  listWorkflowRunsApiV1TenantsTenantIdWorkflowsRunsGet,
  listWorkflowStageMessagesApiV1TenantsTenantIdWorkflowsStageMessagesGet,
  listWorkflowStageRulesApiV1TenantsTenantIdWorkflowsStageRulesGet,
  pauseWorkflowRunApiV1TenantsTenantIdWorkflowsRunsInstanceIdPausePost,
  resumeWorkflowRunApiV1TenantsTenantIdWorkflowsRunsInstanceIdResumePost,
  sendWorkflowStageMessageApiV1TenantsTenantIdWorkflowsStageMessagesMessageIdSendPost,
  turnDownWorkflowStageMessageApiV1TenantsTenantIdWorkflowsStageMessagesMessageIdTurnDownPost,
  type WorkflowsRunDetailResponse,
  type WorkflowsRunModel,
  type WorkflowsStageMessageModel,
  type WorkflowsStageRuleLineModel,
  type WorkflowsStageRuleModel,
  type WorkflowsDefinitionLineModel,
  type WorkflowsDefinitionModel,
  type WorkflowsInstanceLineModel,
  type WorkflowsInstanceModel,
  type WorkflowsKindModel,
  type WorkflowsMoveModel,
  type WorkflowsStageModel,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { only, type Page } from "../records/hooks";

/** The workflows screens' calls: the stages and moves of each kind of record, versioned
 *  and approved by a person, and each record's place in them. */

export type Definition = WorkflowsDefinitionModel;
export type Instance = WorkflowsInstanceModel;
export type WorkflowKind = WorkflowsKindModel;
export type Stage = WorkflowsStageModel;
export type Move = WorkflowsMoveModel;
export type DefinitionLine = WorkflowsDefinitionLineModel;
export type InstanceLine = WorkflowsInstanceLineModel;

export const DEFINITION_STATE: Record<string, string> = { draft: "Draft", approved: "Approved", retired: "Retired" };
export const STAGE_KIND: Record<string, string> = { start: "Start", working: "Working", waiting: "Waiting", done: "Done", cancelled: "Cancelled" };

const see = <T>(what: string, call: () => Promise<T>) => guarded("workflows.see", what, call);

/** A record's place in its workflow, or null when it has none yet (a record older than the
 *  runtime gets one on its first move). */
export const fetchInstanceOf = (tenantId: string, recordType: string, recordId: string): Promise<Instance | null> =>
  see("the record's workflow", () =>
    getWorkflowInstanceOfRecordApiV1TenantsTenantIdWorkflowsInstancesByRecordGet(tenantId, { record_type: recordType, record_id: recordId }),
  ).catch((caught: unknown) => {
    if (caught instanceof ApiError && caught.status === 404) return null;
    throw caught;
  });

export const fetchDefinition = (tenantId: string, id: string) =>
  see("this workflow", () => getWorkflowDefinitionApiV1TenantsTenantIdWorkflowsDefinitionsDefinitionIdGet(tenantId, id));

/** The approved version for a record type. */
export const fetchCurrent = (tenantId: string, recordType: string) =>
  see("the workflow", () => getCurrentWorkflowApiV1TenantsTenantIdWorkflowsDefinitionsCurrentGet(tenantId, { record_type: recordType }));

/** A record's instance and the version it follows (the approved one when it has no
 *  instance yet). */
export async function fetchPlace(tenantId: string, recordType: string, recordId: string) {
  const instance = await fetchInstanceOf(tenantId, recordType, recordId);
  const definition = instance ? await fetchDefinition(tenantId, instance.definition_id) : await fetchCurrent(tenantId, recordType);
  return { instance, definition };
}

export const fetchKinds = (tenantId: string) => see("the kinds of records", () => listWorkflowKindsApiV1TenantsTenantIdWorkflowsKindsGet(tenantId)).then((found) => found.kinds);

export const fetchDefinitions = (tenantId: string, search: { record_type?: string; state?: string; limit?: number; offset?: number }): Promise<Page<Definition>> =>
  see("the workflows", () => listWorkflowDefinitionsApiV1TenantsTenantIdWorkflowsDefinitionsGet(tenantId, only({ ...search }))).then((found) => ({
    rows: found.definitions,
    total: found.total,
  }));

export const fetchVersions = (tenantId: string, id: string) =>
  see("the workflow's versions", () => listWorkflowVersionsApiV1TenantsTenantIdWorkflowsDefinitionsDefinitionIdVersionsGet(tenantId, id)).then((found) => found.versions);

export const fetchDefinitionHistory = (tenantId: string, id: string) =>
  see("the workflow's history", () => getWorkflowDefinitionHistoryApiV1TenantsTenantIdWorkflowsDefinitionsDefinitionIdHistoryGet(tenantId, id)).then((found) => found.lines);

/** A new draft, the next version. With no stages it copies the approved version. */
export const addDraft = (tenantId: string, recordType: string, name: string, note: string) =>
  guarded("workflows.change", "writing workflows", () =>
    addWorkflowDraftApiV1TenantsTenantIdWorkflowsDefinitionsPost(tenantId, { record_type: recordType, ...(name ? { name } : {}), ...(note ? { note } : {}) }),
  );

export const saveDraft = (tenantId: string, id: string, change: { name?: string; stages?: Stage[]; moves?: Move[]; note?: string }) =>
  guarded("workflows.change", "changing draft workflows", () => changeWorkflowDraftApiV1TenantsTenantIdWorkflowsDefinitionsDefinitionIdPut(tenantId, id, change));

/** Approves a draft. A stage that still holds records cannot be removed (409, with the
 *  count). */
export const approveDefinition = (tenantId: string, id: string, note: string) =>
  guarded("workflows.approve", "approving workflows", () => approveWorkflowApiV1TenantsTenantIdWorkflowsDefinitionsDefinitionIdApprovePost(tenantId, id, { note }));

/** Retires a version. The approved one is never retired while records sit in it (409,
 *  with the count). */
export const retireDefinition = (tenantId: string, id: string, reason: string) =>
  guarded("workflows.approve", "retiring workflows", () => retireWorkflowApiV1TenantsTenantIdWorkflowsDefinitionsDefinitionIdRetirePost(tenantId, id, { reason }));

/** Restores an earlier version as a new draft; it applies once approved as usual. */
export const restoreDefinition = (tenantId: string, id: string, note: string) =>
  guarded("workflows.change", "restoring workflows", () => restoreWorkflowVersionApiV1TenantsTenantIdWorkflowsDefinitionsDefinitionIdRestorePost(tenantId, id, { note }));

/** Drafts the version approved before the current one; it applies once approved as usual. */
export const rollBackDefinition = (tenantId: string, id: string, note: string) =>
  guarded("workflows.change", "rolling back workflows", () => rollBackWorkflowApiV1TenantsTenantIdWorkflowsDefinitionsDefinitionIdRollbackPost(tenantId, id, { note }));

export const fetchInstances = (
  tenantId: string,
  search: { record_type: string; stage?: string; frozen?: boolean | null; limit?: number; offset?: number },
): Promise<Page<Instance>> =>
  see("the records", () =>
    listWorkflowInstancesApiV1TenantsTenantIdWorkflowsInstancesGet(tenantId, {
      record_type: search.record_type,
      ...(search.frozen === true || search.frozen === false ? { frozen: search.frozen } : {}),
      ...only({ stage: search.stage, limit: search.limit, offset: search.offset }),
    }),
  ).then((found) => ({ rows: found.instances, total: found.total }));

export const fetchInstance = (tenantId: string, id: string) => see("this record's workflow", () => getWorkflowInstanceApiV1TenantsTenantIdWorkflowsInstancesInstanceIdGet(tenantId, id));

export const fetchInstanceHistory = (tenantId: string, id: string) =>
  see("the record's workflow history", () => getWorkflowInstanceHistoryApiV1TenantsTenantIdWorkflowsInstancesInstanceIdHistoryGet(tenantId, id)).then((found) => found.lines);

export const moveInstance = (tenantId: string, id: string, to: string, reason: string) =>
  guarded("workflows.move", "moving records", () => moveWorkflowInstanceApiV1TenantsTenantIdWorkflowsInstancesInstanceIdMovePost(tenantId, id, reason ? { to, reason } : { to }));

export const setFrozen = (tenantId: string, id: string, frozen: boolean, reason: string) =>
  guarded("workflows.move", frozen ? "freezing records" : "unfreezing records", () =>
    frozen
      ? freezeWorkflowInstanceApiV1TenantsTenantIdWorkflowsInstancesInstanceIdFreezePost(tenantId, id, { reason })
      : unfreezeWorkflowInstanceApiV1TenantsTenantIdWorkflowsInstancesInstanceIdUnfreezePost(tenantId, id, { reason }),
  );

// ---- running workflows ----------------------------------------------------------------

export type Run = WorkflowsRunModel;
export type RunDetail = WorkflowsRunDetailResponse;
export type StageRule = WorkflowsStageRuleModel;
export type StageMessage = WorkflowsStageMessageModel;
export type RuleLine = WorkflowsStageRuleLineModel;
export type RunStatus = "running" | "paused" | "finished";

export const RUN_STATUS: Record<RunStatus, string> = { running: "Running", paused: "Paused", finished: "Finished" };
export const STEP_STATE: Record<string, string> = { passed: "Passed", current: "Here now", ahead: "Ahead", off: "Switched off" };
export const PROBLEM_KIND: Record<string, string> = { timer_refused: "A timed move was refused", message_not_sent: "A message was not sent" };
export const CHANNEL: Record<string, string> = { text: "Text", email: "Email", note: "Note on the record" };
export const MESSAGE_STATUS: Record<string, string> = {
  waiting: "Waiting for a person",
  queued: "Sending automatically",
  sent: "Sent",
  not_sent: "Not sent",
  turned_down: "Turned down",
};
export const RULE_ACTION: Record<string, string> = {
  created: "Made",
  changed: "Changed",
  automatic_on: "Send automatically turned on",
  automatic_off: "Send automatically turned off",
  switched_off: "Switched off",
};

export const fetchRuns = (tenantId: string, search: { record_type?: string; status?: string; stage?: string; limit?: number; offset?: number }): Promise<Page<Run>> =>
  see("the running workflows", () =>
    listWorkflowRunsApiV1TenantsTenantIdWorkflowsRunsGet(
      tenantId,
      only({ record_type: search.record_type, status: search.status as RunStatus | undefined, stage: search.stage, limit: search.limit, offset: search.offset }),
    ),
  ).then((found) => ({ rows: found.runs, total: found.total }));

export const fetchRun = (tenantId: string, id: string) => see("this workflow", () => getWorkflowRunApiV1TenantsTenantIdWorkflowsRunsInstanceIdGet(tenantId, id));

/** Pause (a freeze), resume or cancel a run, with a reason. Each is in the audit log. */
export const actOnRun = (tenantId: string, id: string, action: "pause" | "resume" | "cancel", reason: string) =>
  guarded("workflows.move", action === "cancel" ? "cancelling workflows" : action === "pause" ? "pausing workflows" : "resuming workflows", () =>
    action === "pause"
      ? pauseWorkflowRunApiV1TenantsTenantIdWorkflowsRunsInstanceIdPausePost(tenantId, id, { reason })
      : action === "resume"
        ? resumeWorkflowRunApiV1TenantsTenantIdWorkflowsRunsInstanceIdResumePost(tenantId, id, { reason })
        : cancelWorkflowRunApiV1TenantsTenantIdWorkflowsRunsInstanceIdCancelPost(tenantId, id, { reason }),
  );

// ---- stage messages -------------------------------------------------------------------

export const fetchStageRules = (tenantId: string, recordType = "") =>
  see("the stage rules", () => listWorkflowStageRulesApiV1TenantsTenantIdWorkflowsStageRulesGet(tenantId, only({ record_type: recordType })));

export interface RuleForm {
  record_type: string;
  stage: string;
  channel: "text" | "email" | "note";
  name: string;
  body: string;
  send_automatically: boolean;
  active: boolean;
}

export const addStageRule = (tenantId: string, form: RuleForm) =>
  guarded("workflows.change", "writing stage rules", () => addWorkflowStageRuleApiV1TenantsTenantIdWorkflowsStageRulesPost(tenantId, form));

export const changeStageRule = (tenantId: string, id: string, form: Omit<RuleForm, "record_type">) =>
  guarded("workflows.change", "changing stage rules", () => changeWorkflowStageRuleApiV1TenantsTenantIdWorkflowsStageRulesRuleIdPut(tenantId, id, form));

export const fetchRuleHistory = (tenantId: string, id: string) =>
  see("the rule's history", () => getWorkflowStageRuleHistoryApiV1TenantsTenantIdWorkflowsStageRulesRuleIdHistoryGet(tenantId, id)).then((found) => found.lines);

export const fetchStageMessages = (tenantId: string, search: { status?: string; record_type?: string; limit?: number; offset?: number }): Promise<Page<StageMessage>> =>
  see("the stage messages", () => listWorkflowStageMessagesApiV1TenantsTenantIdWorkflowsStageMessagesGet(tenantId, only({ ...search }))).then((found) => ({
    rows: found.messages,
    total: found.total,
  }));

/** Sends a prepared message, with changed words when given. */
export const sendStageMessage = (tenantId: string, id: string, body: string | null) =>
  guarded("workflows.messages", "sending stage messages", () => sendWorkflowStageMessageApiV1TenantsTenantIdWorkflowsStageMessagesMessageIdSendPost(tenantId, id, body === null ? {} : { body }));

export const turnDownStageMessage = (tenantId: string, id: string, reason: string) =>
  guarded("workflows.messages", "turning down stage messages", () => turnDownWorkflowStageMessageApiV1TenantsTenantIdWorkflowsStageMessagesMessageIdTurnDownPost(tenantId, id, { reason }));

/** The stages a person may move a record to from `stage`, by the definition's moves. */
export function movesFrom(definition: Definition, stage: string) {
  const active = new Map(definition.stages.filter((item) => item.active !== false).map((item) => [item.key, item]));
  return definition.moves
    .filter((move) => move.from_stage === stage && active.has(move.to_stage) && (!move.by || move.by.length === 0 || move.by.includes("person")))
    .map((move) => ({ to: move.to_stage, label: active.get(move.to_stage)?.label ?? move.to_stage, reason: move.reason_required ?? false }));
}

export function stageLabel(definition: Definition | null | undefined, key: string): string {
  return definition?.stages.find((stage) => stage.key === key)?.label ?? key;
}

/** True for the API's refusal when records sit where a change would take them away. */
export const isHeld = (caught: unknown): caught is ApiError => caught instanceof ApiError && caught.status === 409;

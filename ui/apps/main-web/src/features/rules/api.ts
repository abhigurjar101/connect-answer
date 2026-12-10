import {
  addRuleSetDraftApiV1TenantsTenantIdRulesRuleSetsPost,
  approveRuleSetApiV1TenantsTenantIdRulesRuleSetsRuleSetIdApprovePost,
  changeRuleSetDraftApiV1TenantsTenantIdRulesRuleSetsRuleSetIdPut,
  getRuleSetApiV1TenantsTenantIdRulesRuleSetsRuleSetIdGet,
  getRuleSetHistoryApiV1TenantsTenantIdRulesRuleSetsRuleSetIdHistoryGet,
  listRuleKindsApiV1TenantsTenantIdRulesKindsGet,
  listRuleSetsApiV1TenantsTenantIdRulesRuleSetsGet,
  listRuleSetVersionsApiV1TenantsTenantIdRulesRuleSetsRuleSetIdVersionsGet,
  retireRuleSetApiV1TenantsTenantIdRulesRuleSetsRuleSetIdRetirePost,
  endRuleSetApiV1TenantsTenantIdRulesRuleSetsRuleSetIdEndPost,
  listRuleConflictsApiV1TenantsTenantIdRulesConflictsGet,
  listRuleSetConflictsApiV1TenantsTenantIdRulesRuleSetsRuleSetIdConflictsGet,
  restoreRuleSetVersionApiV1TenantsTenantIdRulesRuleSetsRuleSetIdRestorePost,
  rollBackRuleSetApiV1TenantsTenantIdRulesRuleSetsRuleSetIdRollbackPost,
  type RulesConflictModel,
  type RulesDraftBody,
  type RulesHistoryLineModel,
  type RulesKindModel,
  type RulesRuleSetModel,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { only, type Page } from "../records/hooks";

/** The rules screens' calls: the kinds each module registers, and versioned rule sets
 *  that apply only once a person approves them. */

export type RuleKind = RulesKindModel;
export type RuleSet = RulesRuleSetModel;
export type RuleLine = RulesHistoryLineModel;
export type RuleDraft = RulesDraftBody;

export const RULE_STATE: Record<string, string> = { draft: "Draft", approved: "Approved", retired: "Retired" };

const see = <T>(what: string, call: () => Promise<T>) => guarded("rules.see", what, call);

export const fetchKinds = (tenantId: string) => see("the kinds of rules", () => listRuleKindsApiV1TenantsTenantIdRulesKindsGet(tenantId)).then((found) => found.kinds);

export const fetchRuleSets = (
  tenantId: string,
  search: { owner?: string; kind?: string; state?: string; origin?: string; limit?: number; offset?: number },
): Promise<Page<RuleSet>> =>
  see("the rule sets", () => listRuleSetsApiV1TenantsTenantIdRulesRuleSetsGet(tenantId, only({ ...search }))).then((found) => ({
    rows: found.rule_sets,
    total: found.total,
  }));

export const fetchRuleSet = (tenantId: string, id: string) => see("this rule set", () => getRuleSetApiV1TenantsTenantIdRulesRuleSetsRuleSetIdGet(tenantId, id));

export const fetchRuleVersions = (tenantId: string, id: string) =>
  see("the rule set's versions", () => listRuleSetVersionsApiV1TenantsTenantIdRulesRuleSetsRuleSetIdVersionsGet(tenantId, id)).then((found) => found.versions);

export const fetchRuleHistory = (tenantId: string, id: string) =>
  see("the rule set's history", () => getRuleSetHistoryApiV1TenantsTenantIdRulesRuleSetsRuleSetIdHistoryGet(tenantId, id)).then((found) => found.lines);

export const addDraft = (tenantId: string, draft: RuleDraft) =>
  guarded("rules.change", "writing rule sets", () => addRuleSetDraftApiV1TenantsTenantIdRulesRuleSetsPost(tenantId, draft));

export const saveDraft = (tenantId: string, id: string, change: { body?: Record<string, unknown>; name?: string; effective_from?: string | null; note?: string }) =>
  guarded("rules.change", "changing draft rule sets", () => changeRuleSetDraftApiV1TenantsTenantIdRulesRuleSetsRuleSetIdPut(tenantId, id, change));

/** Approving makes the rules apply from `effective_from` (else today), and retires the
 *  approved versions of the same scope that apply from that day or later. */
export const approveRuleSet = (tenantId: string, id: string, effectiveFrom: string, note: string) =>
  guarded("rules.approve", "approving rule sets", () =>
    approveRuleSetApiV1TenantsTenantIdRulesRuleSetsRuleSetIdApprovePost(tenantId, id, { effective_from: effectiveFrom || null, note }),
  );

export const retireRuleSet = (tenantId: string, id: string, reason: string) =>
  guarded("rules.approve", "retiring rule sets", () => retireRuleSetApiV1TenantsTenantIdRulesRuleSetsRuleSetIdRetirePost(tenantId, id, { reason }));

/* ---------- wave 3: restore, roll back, end date and conflicts ---------- */

export type RuleConflict = RulesConflictModel;

/** Restoring an earlier version saves it as a new draft; the approver approves it as usual. */
export const restoreRuleSet = (tenantId: string, id: string, note: string) =>
  guarded("rules.change", "restoring rule sets", () => restoreRuleSetVersionApiV1TenantsTenantIdRulesRuleSetsRuleSetIdRestorePost(tenantId, id, { note }));

/** Rolling back drafts the version approved before this one; nothing changes until approved. */
export const rollBackRuleSet = (tenantId: string, id: string, note: string) =>
  guarded("rules.change", "rolling back rule sets", () => rollBackRuleSetApiV1TenantsTenantIdRulesRuleSetsRuleSetIdRollbackPost(tenantId, id, { note }));

/** The last day an approved version applies. */
export const endRuleSet = (tenantId: string, id: string, lastDay: string, note: string) =>
  guarded("rules.approve", "ending rule sets", () => endRuleSetApiV1TenantsTenantIdRulesRuleSetsRuleSetIdEndPost(tenantId, id, { last_day: lastDay, note }));

export const fetchSetConflicts = (tenantId: string, id: string) =>
  see("the rule set's conflicts", () => listRuleSetConflictsApiV1TenantsTenantIdRulesRuleSetsRuleSetIdConflictsGet(tenantId, id)).then((found) => found.conflicts);

export const fetchConflicts = (tenantId: string, search: { owner: string; kind: string; on?: string }) =>
  see("the rule conflicts", () => listRuleConflictsApiV1TenantsTenantIdRulesConflictsGet(tenantId, { owner: search.owner, kind: search.kind, ...(search.on ? { on: search.on } : {}) })).then(
    (found) => found.conflicts,
  );

export const CONFLICT_LABEL: Record<string, string> = {
  tie: "Same scope and day: neither wins",
  loosens: "Looser than the version it replaces",
  mandatory_lowered: "Lowers a mandatory check",
  disagrees: "Says the opposite of another rule",
};

/** "Payer: P1 · Order type: RENT" */
export function scopeText(scope: Record<string, string>): string {
  return Object.entries(scope)
    .filter(([, value]) => value)
    .map(([key, value]) => `${key.replace(/_/g, " ")}: ${value}`)
    .join(" · ");
}

/** A rule body as a person edits it, or the reason it is not valid JSON of an object. */
export function parseBody(text: string): { body: Record<string, unknown> } | { problem: string } {
  try {
    const value: unknown = JSON.parse(text || "{}");
    if (value === null || typeof value !== "object" || Array.isArray(value)) return { problem: "The rules must be a JSON object, in braces." };
    return { body: value as Record<string, unknown> };
  } catch {
    return { problem: "The rules are not valid JSON." };
  }
}

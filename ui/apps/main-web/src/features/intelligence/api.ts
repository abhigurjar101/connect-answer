import {
  changeIntelligenceGovernanceApiV1TenantsTenantIdIntelligenceGovernancePut,
  exportIntelligenceBacklogApiV1TenantsTenantIdIntelligenceDevelopmentBacklogGet,
  getIntelligenceGovernanceApiV1TenantsTenantIdIntelligenceGovernanceGet,
  listIntelligenceDevelopmentApiV1TenantsTenantIdIntelligenceDevelopmentGet,
  listIntelligenceAchievedApiV1TenantsTenantIdIntelligenceAchievedGet,
  previewIntelligenceGovernanceApiV1TenantsTenantIdIntelligenceGovernancePreviewGet,
  recheckIntelligenceSuggestionApiV1TenantsTenantIdIntelligenceSuggestionsSuggestionIdRecheckGet,
  rollBackIntelligenceSuggestionApiV1TenantsTenantIdIntelligenceSuggestionsSuggestionIdRollbackPost,
  type IntelligenceGovernanceBody,
  type IntelligenceGovernanceModel,
  type IntelligenceGovernancePreviewModel,
  type IntelligenceLessonModel,
  type IntelligenceRecheckModel,
  type IntelligenceSimulationBody,
  type IntelligenceSpecificationModel,
  changeIntelligenceSettingsApiV1TenantsTenantIdIntelligenceSettingsPut,
  decideIntelligenceSuggestionApiV1TenantsTenantIdIntelligenceSuggestionsSuggestionIdDecisionPost,
  getIntelligenceSettingsApiV1TenantsTenantIdIntelligenceSettingsGet,
  getIntelligenceSuggestionApiV1TenantsTenantIdIntelligenceSuggestionsSuggestionIdGet,
  listIntelligenceCapabilitiesApiV1TenantsTenantIdIntelligenceCapabilitiesGet,
  listIntelligenceDetectorsApiV1TenantsTenantIdIntelligenceDetectorsGet,
  listIntelligenceEventsApiV1TenantsTenantIdIntelligenceEventsGet,
  listIntelligenceOutsideApiV1TenantsTenantIdIntelligenceOutsideGet,
  listIntelligenceSuggestionsApiV1TenantsTenantIdIntelligenceSuggestionsGet,
  prepareIntelligenceDraftApiV1TenantsTenantIdIntelligenceSuggestionsSuggestionIdDraftPost,
  simulateIntelligenceSuggestionApiV1TenantsTenantIdIntelligenceSuggestionsSuggestionIdSimulationsPost,
  type IntelligenceCapabilitiesResponse,
  type IntelligenceDecisionBody,
  type IntelligenceDetectorModel,
  type IntelligenceEventsResponse,
  type IntelligenceFigureModel,
  type IntelligenceHistoryModel,
  type IntelligenceOutsideModel,
  type IntelligenceSettingsModel,
  type IntelligenceSimulationModel,
  type IntelligenceSuggestionDetail,
  type IntelligenceSuggestionModel,
  type IntelligenceSuggestionPage,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { only } from "../records/hooks";

/**
 * The Connect Intelligence screens' calls. Connect Intelligence reads what the modules
 * already record, finds patterns with enough evidence, and suggests changes. It never
 * changes anything itself: a person decides, and a rule or workflow change becomes a
 * normal draft that is approved on the Rules or Workflows screen.
 */

export type Suggestion = IntelligenceSuggestionModel;
export type SuggestionPage = IntelligenceSuggestionPage;
export type SuggestionDetail = IntelligenceSuggestionDetail;
export type Detector = IntelligenceDetectorModel;
export type Settings = IntelligenceSettingsModel;
export type Simulation = IntelligenceSimulationModel;
export type HistoryLine = IntelligenceHistoryModel;
export type Outside = IntelligenceOutsideModel;
export type Figure = IntelligenceFigureModel;
export type Capabilities = IntelligenceCapabilitiesResponse;
export type Events = IntelligenceEventsResponse;
export type Decision = IntelligenceDecisionBody["decision"];
export type Status = Suggestion["status"];

export const STATUSES: readonly Status[] = [
  "new",
  "reviewing",
  "simulated",
  "validated",
  "approved",
  "snoozed",
  "applied",
  "measured",
  "rolled_back",
  "dismissed",
  "expired",
];

export const STATUS_TEXT: Record<Status, string> = {
  new: "New",
  reviewing: "Reviewing",
  approved: "Approved",
  dismissed: "Dismissed",
  snoozed: "Snoozed",
  expired: "Expired",
  applied: "Applied",
  measured: "Measured",
  simulated: "Simulated",
  validated: "Validated",
  rolled_back: "Rolled back",
};

export type Governance = IntelligenceGovernanceModel;
export type GovernanceBody = IntelligenceGovernanceBody;
export type GovernancePreview = IntelligenceGovernancePreviewModel;
export type Recheck = IntelligenceRecheckModel;
export type Lesson = IntelligenceLessonModel;
export type Specification = IntelligenceSpecificationModel;
export type Method = NonNullable<IntelligenceSimulationBody["method"]>;

export const METHOD_TEXT: Record<Method, string> = {
  replay: "Past records of the finding",
  holdout: "Earlier records the detector did not use",
  synthetic: "Invented cases with known answers",
  shadow: "Records since the draft was prepared",
  open_orders: "Today's open orders",
};

export const CLASS_TEXT: Record<string, string> = {
  informational: "For information",
  recommendation: "Operational recommendation",
  compliance_alert: "Mandatory compliance alert",
};

export const VERDICT_TEXT: Record<string, string> = { improved: "Improved", unchanged: "No change", worse: "Worse" };

export const RISK_TEXT: Record<string, string> = { low: "Low", medium: "Medium", high: "High" };

export const OUTCOME_TEXT: Record<string, string> = {
  suggested: "Suggested",
  nothing_found: "Nothing found",
  not_enough_data: "Not enough data",
  stopped: "Stopped",
};

export const SOURCE_TEXT: Record<string, string> = { intake: "Intake", ai_agents: "AI agents" };

export const ACTION_TEXT: Record<string, string> = {
  rule_draft: "Rule change, as a draft",
  workflow_draft: "Workflow change, as a draft",
  recommendation: "Recommendation",
  development: "Change to the product",
  check_draft: "New check, as a draft (Check Studio)",
  stage_draft: "Workflow stages and moves, as a draft",
  template_draft: "New template, switched off",
  questionnaire_draft: "Questionnaire change, as a draft",
  instruction_draft: "Employee instructions, as a draft",
  rollback: "Roll back a change, as a draft",
};

export const DRAFT_TARGET: Record<string, { label: string; screen: string; list: string }> = {
  rules: { label: "Rules", screen: "Rules", list: "/app/rules" },
  workflows: { label: "Workflows", screen: "Workflows", list: "/app/workflows" },
  templates: { label: "Templates", screen: "Template library", list: "/app/messaging/library" },
};

const DRAFT_KINDS = new Set([
  "rule_draft",
  "workflow_draft",
  "check_draft",
  "stage_draft",
  "template_draft",
  "questionnaire_draft",
  "instruction_draft",
  "rollback",
]);

/** The decisions a status allows (the API's own table; it checks again). */
const MOVES: Record<Status, readonly Status[]> = {
  new: ["reviewing", "approved", "dismissed", "snoozed"],
  reviewing: ["approved", "dismissed", "snoozed"],
  snoozed: ["new", "reviewing", "approved", "dismissed"],
  simulated: ["validated", "approved", "dismissed", "snoozed"],
  validated: ["approved", "dismissed", "snoozed"],
  approved: ["applied", "dismissed"],
  applied: [],
  dismissed: [],
  expired: [],
  measured: [],
  rolled_back: [],
};

const DECISION_TO: Record<Decision, Status> = {
  review: "reviewing",
  approve: "approved",
  dismiss: "dismissed",
  snooze: "snoozed",
  wake: "new",
  applied: "applied",
  validate: "validated",
};

export function canDecide(status: Status, decision: Decision): boolean {
  return MOVES[status].includes(DECISION_TO[decision]);
}

/** Only a rule or workflow change becomes a draft; a recommendation does not. */
export function proposesDraft(suggestion: Suggestion): boolean {
  return DRAFT_KINDS.has(suggestion.action.kind);
}

/** Where an applied change can be rolled back: it was made through a draft. */
export function canRollBack(suggestion: Suggestion): boolean {
  return (suggestion.status === "applied" || suggestion.status === "measured") && !!suggestion.draft && !suggestion.rollback_draft;
}

/** Where the prepared draft is approved, or null when there is none. */
export function draftLink(suggestion: Suggestion): { to: string; screen: string; list: string } | null {
  const draft = suggestion.draft;
  if (!draft) return null;
  const target = DRAFT_TARGET[draft.target] ?? DRAFT_TARGET[draft.target.split(":")[0] ?? ""];
  if (!target) return null;
  return { to: `${target.list}/${draft.id}`, screen: target.screen, list: target.list };
}

export const MAX_SNOOZE_DAYS = 90;

const see = <T>(what: string, call: () => Promise<T>) => guarded("intelligence.see", what, call);
const decide = <T>(what: string, call: () => Promise<T>) => guarded("intelligence.decide", what, call);

export interface SuggestionSearch {
  status?: Status | "";
  detector?: string;
  scope?: string;
  risk?: string;
  subject?: string;
  since?: string;
  limit?: number;
  offset?: number;
  order?: "recent" | "rank";
  shadow?: boolean;
  suggestion_class?: "" | "informational" | "recommendation" | "compliance_alert";
}

export const fetchSuggestions = (tenantId: string, search: SuggestionSearch = {}): Promise<SuggestionPage> =>
  see("Connect Intelligence suggestions", () =>
    listIntelligenceSuggestionsApiV1TenantsTenantIdIntelligenceSuggestionsGet(
      tenantId,
      only({ ...search, status: search.status || undefined }) as Parameters<typeof listIntelligenceSuggestionsApiV1TenantsTenantIdIntelligenceSuggestionsGet>[1],
    ),
  );

/** How many suggestions are in each status, with the same other filters. */
export async function fetchStatusCounts(tenantId: string, search: Omit<SuggestionSearch, "status" | "limit" | "offset"> = {}) {
  const pages = await Promise.all(STATUSES.map((status) => fetchSuggestions(tenantId, { ...search, status, limit: 1 })));
  const counts = {} as Record<Status, number>;
  STATUSES.forEach((status, index) => {
    counts[status] = pages[index]?.total ?? 0;
  });
  return { counts, stoppedBy: pages[0]?.stopped_by ?? "" };
}

export const fetchSuggestion = (tenantId: string, id: string) =>
  see("this suggestion", () => getIntelligenceSuggestionApiV1TenantsTenantIdIntelligenceSuggestionsSuggestionIdGet(tenantId, id));

export const fetchSettings = (tenantId: string) =>
  see("the Connect Intelligence setting", () => getIntelligenceSettingsApiV1TenantsTenantIdIntelligenceSettingsGet(tenantId));

export const saveSettings = (tenantId: string, enabled: boolean) =>
  guarded("intelligence.settings", "switching Connect Intelligence on or off", () =>
    changeIntelligenceSettingsApiV1TenantsTenantIdIntelligenceSettingsPut(tenantId, { enabled }),
  );

export const fetchDetectors = (tenantId: string) =>
  see("the detectors", () => listIntelligenceDetectorsApiV1TenantsTenantIdIntelligenceDetectorsGet(tenantId));

export const fetchOutside = (tenantId: string, limit = 50) =>
  see("suggestions from other screens", () => listIntelligenceOutsideApiV1TenantsTenantIdIntelligenceOutsideGet(tenantId, { limit }));

export const fetchCapabilities = (tenantId: string, kind = "") =>
  see("the capabilities", () => listIntelligenceCapabilitiesApiV1TenantsTenantIdIntelligenceCapabilitiesGet(tenantId, only({ kind })));

export const fetchEvents = (tenantId: string, eventType = "", limit = 50, offset = 0) =>
  see("the recorded events", () =>
    listIntelligenceEventsApiV1TenantsTenantIdIntelligenceEventsGet(tenantId, only({ event_type: eventType, limit, offset })),
  );

/** A person's decision. Dismissing needs a note; snoozing is for 1 to 90 days. */
export const decideSuggestion = (tenantId: string, id: string, decision: Decision, options: { note?: string; snoozeDays?: number } = {}) => {
  const note = options.note?.trim() ?? "";
  if (decision === "dismiss" && !note) return Promise.reject(new Error("Say why the suggestion is dismissed."));
  if (decision === "snooze") {
    const days = options.snoozeDays ?? 0;
    if (!Number.isInteger(days) || days < 1 || days > MAX_SNOOZE_DAYS) {
      return Promise.reject(new Error(`Snooze for 1 to ${MAX_SNOOZE_DAYS} days.`));
    }
  }
  const body: IntelligenceDecisionBody = { decision, ...(note ? { note } : {}), ...(decision === "snooze" ? { snooze_days: options.snoozeDays } : {}) };
  return decide("deciding on suggestions", () =>
    decideIntelligenceSuggestionApiV1TenantsTenantIdIntelligenceSuggestionsSuggestionIdDecisionPost(tenantId, id, body),
  );
};

/** A normal draft in the owner module, approved (or not) on that screen. */
export const prepareDraft = (tenantId: string, id: string, effectiveFrom = "") =>
  decide("preparing drafts from suggestions", () =>
    prepareIntelligenceDraftApiV1TenantsTenantIdIntelligenceSuggestionsSuggestionIdDraftPost(
      tenantId,
      id,
      effectiveFrom ? { effective_from: effectiveFrom } : undefined,
    ),
  );

/** Baseline against the candidate (on past records by default). Nothing is sent. */
export const simulate = (tenantId: string, id: string, method: Method = "replay") =>
  decide("running simulations", () =>
    simulateIntelligenceSuggestionApiV1TenantsTenantIdIntelligenceSuggestionsSuggestionIdSimulationsPost(tenantId, id, method === "replay" ? undefined : { method }),
  );

/** The evidence, the configuration's version and the simulation checked again now. */
export const fetchRecheck = (tenantId: string, id: string) =>
  see("checking a suggestion again", () => recheckIntelligenceSuggestionApiV1TenantsTenantIdIntelligenceSuggestionsSuggestionIdRecheckGet(tenantId, id));

/** A draft of the version before the applied change, approved (or not) on its own screen. */
export const rollBack = (tenantId: string, id: string) =>
  decide("rolling back changes", () => rollBackIntelligenceSuggestionApiV1TenantsTenantIdIntelligenceSuggestionsSuggestionIdRollbackPost(tenantId, id));

export const fetchGovernance = (tenantId: string) =>
  see("the Connect Intelligence governance", () => getIntelligenceGovernanceApiV1TenantsTenantIdIntelligenceGovernanceGet(tenantId));

export const saveGovernance = (tenantId: string, body: GovernanceBody) =>
  guarded("intelligence.settings", "changing how Connect Intelligence is governed", () =>
    changeIntelligenceGovernanceApiV1TenantsTenantIdIntelligenceGovernancePut(tenantId, body),
  );

export const fetchGovernancePreview = (tenantId: string, people = 2) =>
  guarded("intelligence.settings", "the governance preview", () =>
    previewIntelligenceGovernanceApiV1TenantsTenantIdIntelligenceGovernancePreviewGet(tenantId, { people }),
  );

export const fetchLessons = (tenantId: string) =>
  see("what the changes achieved", () => listIntelligenceAchievedApiV1TenantsTenantIdIntelligenceAchievedGet(tenantId));

export const fetchDevelopment = (tenantId: string) =>
  see("the development opportunities", () => listIntelligenceDevelopmentApiV1TenantsTenantIdIntelligenceDevelopmentGet(tenantId));

/** The engineering backlog file (Markdown), saved by the person to hand on. Nothing is sent. */
export async function downloadBacklog(tenantId: string): Promise<void> {
  const found: unknown = await decide("exporting the backlog", () =>
    exportIntelligenceBacklogApiV1TenantsTenantIdIntelligenceDevelopmentBacklogGet(tenantId),
  );
  const text = typeof found === "string" ? found : JSON.stringify(found);
  const url = URL.createObjectURL(new Blob([text], { type: "text/markdown" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = "intelligence-backlog.md";
  link.click();
  URL.revokeObjectURL(url);
}

/** "0.82" as "82%". */
export function percentText(value: number): string {
  return `${Math.round(value * 100)}%`;
}

/** A figure with its unit. A metric named `..._rate` reads as a percentage. */
export function figureText(value: number, unit = "", metric = ""): string {
  if (metric.endsWith("_rate") || unit === "rate") return percentText(value);
  const shown = Number.isInteger(value) ? value.toLocaleString() : (Math.round(value * 100) / 100).toLocaleString();
  return unit ? `${shown} ${unit}` : shown;
}

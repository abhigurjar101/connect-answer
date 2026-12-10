import {
  approveIntelligenceLessonApiV1TenantsTenantIdIntelligenceLessonsLessonIdApprovePost,
  changeIntelligenceLiveOptionsApiV1TenantsTenantIdIntelligenceLiveOptionsPut,
  getIntelligenceCenterApiV1TenantsTenantIdIntelligenceCenterGet,
  getIntelligenceContextApiV1TenantsTenantIdIntelligenceContextGet,
  getIntelligenceFeedbackChoicesApiV1TenantsTenantIdIntelligenceFeedbackChoicesGet,
  getIntelligenceLiveOptionsApiV1TenantsTenantIdIntelligenceLiveOptionsGet,
  getIntelligenceUpkeepApiV1TenantsTenantIdIntelligenceUpkeepGet,
  interpretIntelligenceSuggestionApiV1TenantsTenantIdIntelligenceSuggestionsSuggestionIdInterpretationPost,
  listIntelligenceIntegrationsApiV1TenantsTenantIdIntelligenceIntegrationsGet,
  listIntelligenceLessonsApiV1TenantsTenantIdIntelligenceLessonsGet,
  listIntelligenceLessonVersionsApiV1TenantsTenantIdIntelligenceLessonsLessonIdVersionsGet,
  listIntelligenceRegistryApiV1TenantsTenantIdIntelligenceRegistryGet,
  rateIntelligenceSuggestionApiV1TenantsTenantIdIntelligenceSuggestionsSuggestionIdRatingPost,
  recordIntelligenceCorrectionApiV1TenantsTenantIdIntelligenceCorrectionsPost,
  refreshIntelligenceContextApiV1TenantsTenantIdIntelligenceContextRefreshPost,
  retireIntelligenceLessonApiV1TenantsTenantIdIntelligenceLessonsLessonIdRetirePost,
  rollBackIntelligenceLessonApiV1TenantsTenantIdIntelligenceLessonsLessonIdRollbackPost,
  type CenterModel,
  type CorrectionBody,
  type IntegrationEntryModel,
  type IntelligenceContextModel,
  type InterpretationModel,
  type LessonModel,
  type LiveOptionsModel,
  type RegistryPage,
  type UpkeepModel,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { only } from "../records/hooks";

/**
 * Connect Intelligence's live work: the context beside a record, feedback and lessons,
 * the optional reasoning model, the Intelligence Center's views, upkeep and the
 * registries. Nothing here changes a record; the API checks every permission again.
 */

export type LiveContext = IntelligenceContextModel;
export type Lesson = LessonModel;
export type Center = CenterModel;
export type Upkeep = UpkeepModel;
export type IntegrationEntry = IntegrationEntryModel;
export type Registry = RegistryPage;
export type LiveOptions = LiveOptionsModel;
export type Interpretation = InterpretationModel;
export type Correction = CorrectionBody;

/** The screens that show live context, as the API names them. */
export type ScreenKey = "order" | "resupply_cycle" | "claim" | "payer" | "workflow" | "lead" | "campaign";

const see = <T>(what: string, call: () => Promise<T>) => guarded("intelligence.see", what, call);
const decide = <T>(what: string, call: () => Promise<T>) => guarded("intelligence.decide", what, call);

export const fetchContext = (tenantId: string, screen: ScreenKey, recordId: string) =>
  see("Connect Intelligence's context", () =>
    getIntelligenceContextApiV1TenantsTenantIdIntelligenceContextGet(tenantId, { screen, record_id: recordId }),
  );

/** Run the screen's detectors again now (at most every few minutes per organization). */
export const refreshContext = (tenantId: string, screen: ScreenKey) =>
  see("refreshing Connect Intelligence", () => refreshIntelligenceContextApiV1TenantsTenantIdIntelligenceContextRefreshPost(tenantId, { screen }));

export const rateSuggestion = (tenantId: string, id: string, useful: boolean, reason = "") =>
  see("rating suggestions", () =>
    rateIntelligenceSuggestionApiV1TenantsTenantIdIntelligenceSuggestionsSuggestionIdRatingPost(tenantId, id, { useful, reason }),
  );

export const fetchFeedbackChoices = (tenantId: string) =>
  see("the correction reasons", () => getIntelligenceFeedbackChoicesApiV1TenantsTenantIdIntelligenceFeedbackChoicesGet(tenantId));

/** A correction is kept as codes and hashes, and as a lesson on its own record only. */
export const recordCorrection = (tenantId: string, body: Correction) =>
  see("recording corrections", () => recordIntelligenceCorrectionApiV1TenantsTenantIdIntelligenceCorrectionsPost(tenantId, body));

export const fetchLessons = (tenantId: string, state = "", limit = 50, offset = 0) =>
  see("the lessons", () => listIntelligenceLessonsApiV1TenantsTenantIdIntelligenceLessonsGet(tenantId, only({ state, limit, offset })));

export const fetchLessonVersions = (tenantId: string, id: string) =>
  see("the lesson's versions", () => listIntelligenceLessonVersionsApiV1TenantsTenantIdIntelligenceLessonsLessonIdVersionsGet(tenantId, id));

export const approveLesson = (tenantId: string, id: string, note = "") =>
  decide("approving lessons", () => approveIntelligenceLessonApiV1TenantsTenantIdIntelligenceLessonsLessonIdApprovePost(tenantId, id, { note }));

export const retireLesson = (tenantId: string, id: string, note = "") =>
  decide("retiring lessons", () => retireIntelligenceLessonApiV1TenantsTenantIdIntelligenceLessonsLessonIdRetirePost(tenantId, id, { note }));

export const rollBackLesson = (tenantId: string, id: string) =>
  decide("rolling back lessons", () => rollBackIntelligenceLessonApiV1TenantsTenantIdIntelligenceLessonsLessonIdRollbackPost(tenantId, id));

export const interpret = (tenantId: string, id: string) =>
  decide("asking for an interpretation", () =>
    interpretIntelligenceSuggestionApiV1TenantsTenantIdIntelligenceSuggestionsSuggestionIdInterpretationPost(tenantId, id),
  );

export const fetchLiveOptions = (tenantId: string) =>
  see("Connect Intelligence's options", () => getIntelligenceLiveOptionsApiV1TenantsTenantIdIntelligenceLiveOptionsGet(tenantId));

export const saveLiveOptions = (tenantId: string, keepDays: number, reasoning: boolean) =>
  guarded("intelligence.settings", "changing Connect Intelligence's options", () =>
    changeIntelligenceLiveOptionsApiV1TenantsTenantIdIntelligenceLiveOptionsPut(tenantId, { keep_days: keepDays, reasoning }),
  );

export interface CenterSearch {
  employee?: string;
  scope?: string;
  since?: string;
  until?: string;
}

export const fetchCenter = (tenantId: string, search: CenterSearch = {}) =>
  see("the Intelligence Center", () =>
    getIntelligenceCenterApiV1TenantsTenantIdIntelligenceCenterGet(
      tenantId,
      only({ ...search }) as Parameters<typeof getIntelligenceCenterApiV1TenantsTenantIdIntelligenceCenterGet>[1],
    ),
  );

export const fetchUpkeep = (tenantId: string) => see("the event store's counters", () => getIntelligenceUpkeepApiV1TenantsTenantIdIntelligenceUpkeepGet(tenantId));

export const fetchRegistry = (tenantId: string, kind = "", limit = 200, offset = 0) =>
  see("the registry", () => listIntelligenceRegistryApiV1TenantsTenantIdIntelligenceRegistryGet(tenantId, only({ kind, limit, offset })));

export const fetchIntegrations = (tenantId: string) =>
  guarded("integrations.see", "the integration registry", () => listIntelligenceIntegrationsApiV1TenantsTenantIdIntelligenceIntegrationsGet(tenantId));

export const EMPLOYEE_TEXT: Record<string, string> = {
  "": "No AI employee (your own work)",
  intake: "Intake",
  eligibility: "Eligibility",
  insurance_agent: "Insurance agent",
  acquisition: "Acquisition",
  communication_agent: "Communication agent",
  customer_service: "Customer service",
  scribe: "Scribe",
  resupply: "Resupply",
};

export const LESSON_STATE_TEXT: Record<string, string> = {
  case: "This record only",
  proposed: "Proposed",
  active: "Active",
  retired: "Retired",
  rolled_back: "Rolled back",
};

export const HEALTH_TEXT: Record<string, string> = {
  unused: "No calls",
  healthy: "Healthy",
  degraded: "Some calls failed",
  failing: "Most calls failed",
};

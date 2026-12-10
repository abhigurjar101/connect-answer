import {
  addCrmAccountApiV1TenantsTenantIdCrmAccountsPost,
  addCrmActivityApiV1TenantsTenantIdCrmAccountsAccountIdActivitiesPost,
  addCrmContactApiV1TenantsTenantIdCrmAccountsAccountIdContactsPost,
  addCrmGoalApiV1TenantsTenantIdCrmGoalsPost,
  addCrmStopApiV1TenantsTenantIdCrmVisitPlansPlanIdStopsPost,
  addCrmTaskApiV1TenantsTenantIdCrmAccountsAccountIdTasksPost,
  addCrmVisitPlanApiV1TenantsTenantIdCrmVisitPlansPost,
  changeCrmAccountApiV1TenantsTenantIdCrmAccountsAccountIdPut,
  changeCrmContactApiV1TenantsTenantIdCrmAccountsAccountIdContactsContactIdPut,
  changeCrmGoalApiV1TenantsTenantIdCrmGoalsGoalIdPut,
  getCrmAccountApiV1TenantsTenantIdCrmAccountsAccountIdGet,
  getCrmSettingsApiV1TenantsTenantIdCrmSettingsGet,
  getCrmVisitPlanApiV1TenantsTenantIdCrmVisitPlansPlanIdGet,
  getDirectoryPersonApiV1TenantsTenantIdDirectoryPeoplePersonIdGet,
  getDirectoryPlaceApiV1TenantsTenantIdDirectoryPlacesPlaceIdGet,
  listCrmAccountHistoryApiV1TenantsTenantIdCrmAccountsAccountIdHistoryGet,
  listCrmAccountReferralsApiV1TenantsTenantIdCrmAccountsAccountIdReferralsGet,
  listCrmAccountsApiV1TenantsTenantIdCrmAccountsGet,
  listCrmActivitiesApiV1TenantsTenantIdCrmActivitiesGet,
  listCrmContactsApiV1TenantsTenantIdCrmAccountsAccountIdContactsGet,
  listCrmGoalsApiV1TenantsTenantIdCrmGoalsGet,
  listCrmReferralsApiV1TenantsTenantIdCrmReferralsGet,
  listCrmTasksApiV1TenantsTenantIdCrmAccountsAccountIdTasksGet,
  listCrmVisitPlanHistoryApiV1TenantsTenantIdCrmVisitPlansPlanIdHistoryGet,
  listCrmVisitPlansApiV1TenantsTenantIdCrmVisitPlansGet,
  moveCrmAccountApiV1TenantsTenantIdCrmAccountsAccountIdStatusPost,
  moveCrmVisitPlanApiV1TenantsTenantIdCrmVisitPlansPlanIdStatusPost,
  putCrmSettingsApiV1TenantsTenantIdCrmSettingsPut,
  skipCrmStopApiV1TenantsTenantIdCrmVisitPlansPlanIdStopsStopIdSkipPost,
  visitCrmStopApiV1TenantsTenantIdCrmVisitPlansPlanIdStopsStopIdVisitPost,
  type CrmAccountBody,
  type CrmAccountChangeBody,
  type CrmAccountModel,
  type CrmActivityBody,
  type CrmActivityModel,
  type CrmContactBody,
  type CrmContactModel,
  type CrmGoalBody,
  type CrmGoalModel,
  type CrmMoveModel,
  type CrmPlanBody,
  type CrmPlanDetailModel,
  type CrmPlanModel,
  type CrmReferralPointModel,
  type CrmReferralRowModel,
  type CrmSettingsModel,
  type CrmStopBody,
  type CrmStopModel,
  type CrmTaskModel,
  type CrmVisitBody,
  type ListCrmAccountsApiV1TenantsTenantIdCrmAccountsGetParams,
  type ListCrmActivitiesApiV1TenantsTenantIdCrmActivitiesGetParams,
  type ListCrmGoalsApiV1TenantsTenantIdCrmGoalsGetParams,
  type ListCrmReferralsApiV1TenantsTenantIdCrmReferralsGetParams,
  type ListCrmVisitPlansApiV1TenantsTenantIdCrmVisitPlansGetParams,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { only, type Page } from "../records/hooks";

/** The CRM screens' calls: accounts over directory people and places, their contacts,
 *  activities, tasks and referral counts, visit plans with stops, goals and the gone
 *  quiet rule. Every list is searched, filtered, sorted and paged by the route. */

export type Account = CrmAccountModel;
export type AccountMove = CrmMoveModel;
export type AccountContact = CrmContactModel;
export type ContactInput = CrmContactBody;
export type Activity = CrmActivityModel;
export type ActivityInput = CrmActivityBody;
export type CrmTask = CrmTaskModel;
export type ReferralPoint = CrmReferralPointModel;
export type ReferralRow = CrmReferralRowModel;
export type Plan = CrmPlanModel;
export type PlanDetail = CrmPlanDetailModel;
export type Stop = CrmStopModel;
export type StopInput = CrmStopBody;
export type VisitInput = CrmVisitBody;
export type Goal = CrmGoalModel;
export type GoalInput = CrmGoalBody;
export type CrmSettings = CrmSettingsModel;

export type AccountStatus = Account["status"];
export type PlanStatus = Plan["status"];

export const ACCOUNT_STATUS: Record<AccountStatus, string> = { prospect: "Prospect", active: "Active", dormant: "Dormant", lost: "Lost" };
export const TIER: Record<string, string> = { a: "Tier A", b: "Tier B", c: "Tier C" };
export const KIND: Record<string, string> = { person: "Person", place: "Place" };
export const PLAN_STATUS: Record<PlanStatus, string> = { planned: "Planned", done: "Done", cancelled: "Cancelled" };
export const STOP_STATUS: Record<string, string> = { planned: "Planned", visited: "Visited", skipped: "Skipped" };
export const ACTIVITY_KIND: Record<string, string> = { visit: "Visit", call: "Call", email: "Email", lunch: "Lunch", drop_off: "Drop-off", note: "Note" };
export const METRIC: Record<string, string> = { referrals: "Referrals", visits: "Visits", activities: "Activities", new_accounts: "New accounts" };

/** The status moves the module allows (crm rule R2), with the words for each button. */
export const ACCOUNT_MOVES: Record<AccountStatus, AccountStatus[]> = {
  prospect: ["active", "lost"],
  active: ["dormant", "lost"],
  dormant: ["active", "lost"],
  lost: ["prospect"],
};

/** Lost, and reopening a lost account, need a reason. */
export const moveNeedsReason = (from: AccountStatus, to: AccountStatus) => to === "lost" || from === "lost";

export const MOVE_LABEL: Record<AccountStatus, string> = { prospect: "Reopen as a prospect", active: "Make active", dormant: "Mark dormant", lost: "Mark lost" };

/** A plan still planned is done or cancelled; cancelling needs a reason. */
export const PLAN_MOVES: Record<PlanStatus, PlanStatus[]> = { planned: ["done", "cancelled"], done: [], cancelled: [] };

const see = <T>(what: string, call: () => Promise<T>) => guarded("crm.see", what, call);
const change = <T>(what: string, call: () => Promise<T>) => guarded("crm.change", what, call);
const setup = <T>(what: string, call: () => Promise<T>) => guarded("crm.settings.change", what, call);

/* ---------- accounts ---------- */

export interface AccountSearch {
  q?: string;
  status?: string;
  owner_user_id?: string;
  tier?: string;
  kind?: string;
  created_from?: string;
  created_to?: string;
  sort?: string;
  limit?: number;
  offset?: number;
}

type AccountParams = ListCrmAccountsApiV1TenantsTenantIdCrmAccountsGetParams;

export const fetchAccounts = (tenantId: string, search: AccountSearch = {}): Promise<Page<Account>> => {
  const { status, ...rest } = search;
  const params = only({ ...rest }) as AccountParams;
  if (status) params.status = [status as AccountStatus];
  return see("the accounts", () => listCrmAccountsApiV1TenantsTenantIdCrmAccountsGet(tenantId, params)).then((found) => ({ rows: found.accounts, total: found.total }));
};

export const fetchAccount = (tenantId: string, id: string) => see("this account", () => getCrmAccountApiV1TenantsTenantIdCrmAccountsAccountIdGet(tenantId, id));

export const addAccount = (tenantId: string, body: CrmAccountBody) => {
  const sent: CrmAccountBody = { directory_kind: body.directory_kind, directory_id: body.directory_id, owner_user_id: body.owner_user_id || null };
  if (body.territory?.trim()) sent.territory = body.territory.trim();
  if (body.tier) sent.tier = body.tier;
  return change("adding accounts", () => addCrmAccountApiV1TenantsTenantIdCrmAccountsPost(tenantId, sent));
};

export const saveAccount = (tenantId: string, id: string, body: CrmAccountChangeBody) =>
  change("changing accounts", () =>
    changeCrmAccountApiV1TenantsTenantIdCrmAccountsAccountIdPut(tenantId, id, { owner_user_id: body.owner_user_id || null, territory: (body.territory ?? "").trim(), tier: body.tier }),
  );

export const moveAccount = (tenantId: string, id: string, to: AccountStatus, reason: string) => {
  const body: { to: AccountStatus; reason?: string } = { to };
  if (reason.trim()) body.reason = reason.trim();
  return change("moving an account's status", () => moveCrmAccountApiV1TenantsTenantIdCrmAccountsAccountIdStatusPost(tenantId, id, body));
};

export const fetchAccountHistory = (tenantId: string, id: string) => see("the account's history", () => listCrmAccountHistoryApiV1TenantsTenantIdCrmAccountsAccountIdHistoryGet(tenantId, id));

/* ---------- contacts at the account ---------- */

export const fetchAccountContacts = (tenantId: string, id: string, includeInactive = false) =>
  see("the account's contacts", () => listCrmContactsApiV1TenantsTenantIdCrmAccountsAccountIdContactsGet(tenantId, id, includeInactive ? { include_inactive: true } : undefined));

function contactBody(input: ContactInput): ContactInput {
  return {
    name: input.name.trim(),
    role: (input.role ?? "").trim(),
    phone: (input.phone ?? "").trim(),
    email: (input.email ?? "").trim(),
    directory_person_id: input.directory_person_id || null,
    active: input.active ?? true,
  };
}

export const addAccountContact = (tenantId: string, accountId: string, input: ContactInput) =>
  change("adding contacts at an account", () => addCrmContactApiV1TenantsTenantIdCrmAccountsAccountIdContactsPost(tenantId, accountId, contactBody(input)));

export const saveAccountContact = (tenantId: string, accountId: string, contactId: string, input: ContactInput) =>
  change("changing contacts at an account", () => changeCrmContactApiV1TenantsTenantIdCrmAccountsAccountIdContactsContactIdPut(tenantId, accountId, contactId, contactBody(input)));

/* ---------- activities ---------- */

export interface ActivitySearch {
  q?: string;
  kind?: string;
  account_id?: string;
  by_user?: string;
  occurred_from?: string;
  occurred_to?: string;
  sort?: string;
  limit?: number;
  offset?: number;
}

type ActivityParams = ListCrmActivitiesApiV1TenantsTenantIdCrmActivitiesGetParams;

export const fetchActivities = (tenantId: string, search: ActivitySearch = {}): Promise<Page<Activity>> => {
  const { kind, ...rest } = search;
  const params = only({ ...rest }) as ActivityParams;
  if (kind) params.kind = [kind as Activity["kind"]];
  return see("the activities", () => listCrmActivitiesApiV1TenantsTenantIdCrmActivitiesGet(tenantId, params)).then((found) => ({ rows: found.activities, total: found.total }));
};

/** Records an activity. It is written once and never changed; its notes are sealed. */
export const addActivity = (tenantId: string, accountId: string, input: ActivityInput) => {
  const body: ActivityInput = { kind: input.kind };
  if (input.occurred_at) body.occurred_at = input.occurred_at;
  if (input.outcome?.trim()) body.outcome = input.outcome.trim();
  if (input.notes?.trim()) body.notes = input.notes.trim();
  if (input.follow_up_on) body.follow_up_on = input.follow_up_on;
  if (input.contact_id) body.contact_id = input.contact_id;
  return change("recording activities", () => addCrmActivityApiV1TenantsTenantIdCrmAccountsAccountIdActivitiesPost(tenantId, accountId, body));
};

/* ---------- tasks ---------- */

export const fetchAccountTasks = (tenantId: string, id: string) => see("the account's tasks", () => listCrmTasksApiV1TenantsTenantIdCrmAccountsAccountIdTasksGet(tenantId, id));

export const addAccountTask = (tenantId: string, id: string, title: string, dueOn: string) =>
  change("adding tasks", () => addCrmTaskApiV1TenantsTenantIdCrmAccountsAccountIdTasksPost(tenantId, id, dueOn ? { title: title.trim(), due_on: dueOn } : { title: title.trim() }));

/* ---------- referrals ---------- */

export type Period = "day" | "week" | "month";

export const fetchAccountReferrals = (tenantId: string, id: string, start: string, end: string, period: Period) =>
  see("the account's referrals", () => listCrmAccountReferralsApiV1TenantsTenantIdCrmAccountsAccountIdReferralsGet(tenantId, id, { start, end, period }));

export interface ReferralSearch {
  start: string;
  end: string;
  q?: string;
  status?: string;
  owner_user_id?: string;
  tier?: string;
  kind?: string;
  sort?: string;
  limit?: number;
  offset?: number;
}

type ReferralParams = ListCrmReferralsApiV1TenantsTenantIdCrmReferralsGetParams;

export const fetchReferrals = (tenantId: string, search: ReferralSearch): Promise<Page<ReferralRow>> => {
  const { status, start, end, ...rest } = search;
  const params = { start, end, ...only({ ...rest }) } as ReferralParams;
  if (status) params.status = [status as AccountStatus];
  return see("the referral counts", () => listCrmReferralsApiV1TenantsTenantIdCrmReferralsGet(tenantId, params)).then((found) => ({ rows: found.rows, total: found.total }));
};

/* ---------- visit plans ---------- */

export interface PlanSearch {
  q?: string;
  rep_user_id?: string;
  status?: string;
  day_from?: string;
  day_to?: string;
  sort?: string;
  limit?: number;
  offset?: number;
}

type PlanParams = ListCrmVisitPlansApiV1TenantsTenantIdCrmVisitPlansGetParams;

export const fetchPlans = (tenantId: string, search: PlanSearch = {}): Promise<Page<Plan>> => {
  const { status, ...rest } = search;
  const params = only({ ...rest }) as PlanParams;
  if (status) params.status = [status as PlanStatus];
  return see("the visit plans", () => listCrmVisitPlansApiV1TenantsTenantIdCrmVisitPlansGet(tenantId, params)).then((found) => ({ rows: found.plans, total: found.total }));
};

export const addPlan = (tenantId: string, body: CrmPlanBody) =>
  change("adding visit plans", () => addCrmVisitPlanApiV1TenantsTenantIdCrmVisitPlansPost(tenantId, { rep_user_id: body.rep_user_id, day: body.day, notes: (body.notes ?? "").trim() }));

export const fetchPlan = (tenantId: string, id: string) => see("this visit plan", () => getCrmVisitPlanApiV1TenantsTenantIdCrmVisitPlansPlanIdGet(tenantId, id));

export const fetchPlanHistory = (tenantId: string, id: string) => see("the plan's history", () => listCrmVisitPlanHistoryApiV1TenantsTenantIdCrmVisitPlansPlanIdHistoryGet(tenantId, id));

export const movePlan = (tenantId: string, id: string, to: PlanStatus, reason: string) => {
  const body: { to: PlanStatus; reason?: string } = { to };
  if (reason.trim()) body.reason = reason.trim();
  return change("moving a visit plan", () => moveCrmVisitPlanApiV1TenantsTenantIdCrmVisitPlansPlanIdStatusPost(tenantId, id, body));
};

/** Adds a stop. Booking needs a time; the appointment is a request in scheduling. */
export const addStop = (tenantId: string, planId: string, input: StopInput) => {
  const body: StopInput = { account_id: input.account_id };
  if (input.planned_at) body.planned_at = input.planned_at;
  if (input.minutes) body.minutes = input.minutes;
  if (input.book) body.book = true;
  return change("adding stops", () => addCrmStopApiV1TenantsTenantIdCrmVisitPlansPlanIdStopsPost(tenantId, planId, body));
};

export const visitStop = (tenantId: string, planId: string, stopId: string, input: VisitInput) => {
  const body: VisitInput = {};
  if (input.kind) body.kind = input.kind;
  if (input.outcome?.trim()) body.outcome = input.outcome.trim();
  if (input.notes?.trim()) body.notes = input.notes.trim();
  if (input.follow_up_on) body.follow_up_on = input.follow_up_on;
  return change("recording visits", () => visitCrmStopApiV1TenantsTenantIdCrmVisitPlansPlanIdStopsStopIdVisitPost(tenantId, planId, stopId, body));
};

export const skipStop = (tenantId: string, planId: string, stopId: string, reason: string) =>
  change("skipping stops", () => skipCrmStopApiV1TenantsTenantIdCrmVisitPlansPlanIdStopsStopIdSkipPost(tenantId, planId, stopId, { reason: reason.trim() }));

/* ---------- goals ---------- */

export interface GoalSearch {
  rep_user_id?: string;
  metric?: string;
  period_from?: string;
  period_to?: string;
  sort?: string;
  limit?: number;
  offset?: number;
}

export const fetchGoals = (tenantId: string, search: GoalSearch = {}): Promise<Page<Goal>> =>
  see("the goals", () => listCrmGoalsApiV1TenantsTenantIdCrmGoalsGet(tenantId, only({ ...search }) as ListCrmGoalsApiV1TenantsTenantIdCrmGoalsGetParams)).then((found) => ({ rows: found.goals, total: found.total }));

export const addGoal = (tenantId: string, body: GoalInput) => setup("setting goals", () => addCrmGoalApiV1TenantsTenantIdCrmGoalsPost(tenantId, body));

export const saveGoal = (tenantId: string, id: string, target: number) => setup("changing goals", () => changeCrmGoalApiV1TenantsTenantIdCrmGoalsGoalIdPut(tenantId, id, { target }));

/* ---------- settings ---------- */

export const fetchSettings = (tenantId: string) => see("the CRM settings", () => getCrmSettingsApiV1TenantsTenantIdCrmSettingsGet(tenantId));

export const saveSettings = (tenantId: string, value: CrmSettings) => setup("changing the gone quiet rule", () => putCrmSettingsApiV1TenantsTenantIdCrmSettingsPut(tenantId, value));

/* ---------- the directory record behind an account ---------- */

/** The NPI of the directory person or place the account names, "" when it has none. Read
 *  from the directory each time; crm keeps no copy. */
export const fetchAccountNpi = (tenantId: string, account: Pick<Account, "directory_kind" | "directory_id">): Promise<string> =>
  guarded("directory.see", "the directory record", (): Promise<{ npi?: string | null }> =>
    account.directory_kind === "person"
      ? getDirectoryPersonApiV1TenantsTenantIdDirectoryPeoplePersonIdGet(tenantId, account.directory_id)
      : getDirectoryPlaceApiV1TenantsTenantIdDirectoryPlacesPlaceIdGet(tenantId, account.directory_id),
  ).then((found) => (found.npi ?? "").trim());

/* ---------- words ---------- */

/** "7 of 10 (70%)", in whole percents. */
export function progressText(goal: Pick<Goal, "actual" | "target">): string {
  const percent = goal.target > 0 ? Math.floor((goal.actual * 100) / goal.target) : 0;
  return `${goal.actual} of ${goal.target} (${percent}%)`;
}

/** "Prospect to Active". */
export const moveText = (move: AccountMove, labels: Record<string, string>) =>
  [move.from_status ? (labels[move.from_status] ?? move.from_status) : "", labels[move.to_status] ?? move.to_status].filter(Boolean).join(" to ");

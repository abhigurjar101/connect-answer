import {
  addSchedulingHourExceptionApiV1TenantsTenantIdSchedulingOwnerOwnerIdHourExceptionsPost,
  addSchedulingHourRuleApiV1TenantsTenantIdSchedulingOwnerOwnerIdHourRulesPost,
  addSchedulingRouteStopsApiV1TenantsTenantIdSchedulingRoutesRouteIdStopsPost,
  addSchedulingRouteTransfersApiV1TenantsTenantIdSchedulingRoutesRouteIdTransfersPost,
  cancelSchedulingRouteApiV1TenantsTenantIdSchedulingRoutesRouteIdCancelPost,
  endSchedulingHourRuleApiV1TenantsTenantIdSchedulingHourRulesRuleIdEndPost,
  getSchedulingCalendarApiV1TenantsTenantIdSchedulingCalendarGet,
  getSchedulingCapacityApiV1TenantsTenantIdSchedulingCapacityGet,
  getSchedulingMapPictureApiV1TenantsTenantIdSchedulingMapPictureGet,
  getSchedulingRouteProposalApiV1TenantsTenantIdSchedulingRoutesRouteIdProposalGet,
  importSchedulingRouteFeedApiV1TenantsTenantIdSchedulingRoutesFeedPost,
  listSchedulingDeliveriesTodayApiV1TenantsTenantIdSchedulingRoutesTodayGet,
  listSchedulingHourExceptionsApiV1TenantsTenantIdSchedulingOwnerOwnerIdHourExceptionsGet,
  listSchedulingHourRulesApiV1TenantsTenantIdSchedulingOwnerOwnerIdHourRulesGet,
  listSchedulingPositionsApiV1TenantsTenantIdSchedulingPositionsGet,
  listSchedulingRouteQueueApiV1TenantsTenantIdSchedulingRoutesQueueGet,
  listSchedulingRoutesApiV1TenantsTenantIdSchedulingRoutesGet,
  listSchedulingSuggestionsApiV1TenantsTenantIdSchedulingAppointmentsAppointmentIdSuggestionsGet,
  moveSchedulingStopApiV1TenantsTenantIdSchedulingStopsStopIdMovePost,
  orderSchedulingRouteApiV1TenantsTenantIdSchedulingRoutesRouteIdOrderPost,
  planSchedulingRouteApiV1TenantsTenantIdSchedulingRoutesPost,
  previewSchedulingHourSplitApiV1TenantsTenantIdSchedulingHourRulesRuleIdSplitPreviewPost,
  reassignSchedulingAppointmentApiV1TenantsTenantIdSchedulingAppointmentsAppointmentIdReassignPost,
  removeSchedulingBlockApiV1TenantsTenantIdSchedulingBlocksBlockIdRemovePost,
  removeSchedulingHourExceptionApiV1TenantsTenantIdSchedulingHourExceptionsExceptionIdRemovePost,
  removeSchedulingStopApiV1TenantsTenantIdSchedulingStopsStopIdRemovePost,
  splitSchedulingHourRuleApiV1TenantsTenantIdSchedulingHourRulesRuleIdSplitPost,
  takeSchedulingRouteProposalApiV1TenantsTenantIdSchedulingRoutesRouteIdProposalTakePost,
  timeSchedulingRouteApiV1TenantsTenantIdSchedulingRoutesRouteIdTimesPost,
  type SchedulingHourExceptionBody,
  type SchedulingHourExceptionModel,
  type SchedulingHourRuleBody,
  type SchedulingHourRuleModel,
  type SchedulingHourSplitBody,
  type SchedulingLoadModel,
  type SchedulingPlaceModel,
  type SchedulingProposalModel,
  type SchedulingQueueResponse,
  type SchedulingRouteModel,
  type SchedulingStopModel,
  type SchedulingSuggestionModel,
  type SchedulingTodayLineModel,
  type SchedulingTransferModel,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";

/** Routes, repeating hours, one-day changes, the calendar, capacity and suggestions. */

export type Route = SchedulingRouteModel;
export type Stop = SchedulingStopModel;
export type Proposal = SchedulingProposalModel;
export type Load = SchedulingLoadModel;
export type Suggestion = SchedulingSuggestionModel;
export type TodayLine = SchedulingTodayLineModel;
export type Transfer = SchedulingTransferModel;
export type Place = SchedulingPlaceModel;
export type Queue = Required<SchedulingQueueResponse>;
export type HourRule = SchedulingHourRuleModel;
export type HourRuleInput = SchedulingHourRuleBody;
export type HourSplit = SchedulingHourSplitBody;
export type HourException = SchedulingHourExceptionModel;
export type HourExceptionInput = SchedulingHourExceptionBody;
export type Owner = "resources" | "branches";

const see = <T>(what: string, call: () => Promise<T>) => guarded("scheduling.see", what, call);
const book = <T>(what: string, call: () => Promise<T>) => guarded("scheduling.change", what, call);
const settings = <T>(what: string, call: () => Promise<T>) => guarded("scheduling.settings.change", what, call);
const plan = <T>(what: string, call: () => Promise<T>) => guarded("scheduling.routes.change", what, call);

const withBranch = (branchId?: string) => (branchId ? { branch_id: branchId } : {});

export const fetchCalendar = (tenantId: string, firstDay: string, lastDay: string, filter: { resource_id?: string; branch_id?: string } = {}) =>
  see("the calendar", () =>
    getSchedulingCalendarApiV1TenantsTenantIdSchedulingCalendarGet(tenantId, {
      first_day: firstDay,
      last_day: lastDay,
      ...(filter.resource_id ? { resource_id: filter.resource_id } : {}),
      ...withBranch(filter.branch_id),
    }),
  );

export const fetchCapacity = (tenantId: string, day: string, branchId?: string) =>
  see("the capacity", () => getSchedulingCapacityApiV1TenantsTenantIdSchedulingCapacityGet(tenantId, { day, ...withBranch(branchId) })).then((found) => found.resources);

/** The day's deliveries on no route, the transfers waiting to be carried, and where each delivery could go out from. */
export const fetchQueue = (tenantId: string, day: string, branchId?: string): Promise<Queue> =>
  see("the deliveries waiting for a route", () => listSchedulingRouteQueueApiV1TenantsTenantIdSchedulingRoutesQueueGet(tenantId, { day, ...withBranch(branchId) })).then((found) => ({
    appointments: found.appointments,
    transfers: found.transfers ?? [],
    served_from: found.served_from ?? [],
  }));

/** The best place each appointment goes out from (the first location serving its ZIP code), by appointment. */
export function servedFrom(queue: Pick<Queue, "served_from">): Map<string, Place[]> {
  return new Map(queue.served_from.map((line) => [line.appointment_id, line.places]));
}

export const addTransfers = (tenantId: string, routeId: string, transferIds: string[]) =>
  plan("putting transfers on a route", () => addSchedulingRouteTransfersApiV1TenantsTenantIdSchedulingRoutesRouteIdTransfersPost(tenantId, routeId, { transfer_ids: transferIds }));

export const orderRoute = (tenantId: string, routeId: string, stopIds: string[]) =>
  plan("ordering a route", () => orderSchedulingRouteApiV1TenantsTenantIdSchedulingRoutesRouteIdOrderPost(tenantId, routeId, { stop_ids: stopIds }));

export const fetchToday = (tenantId: string, day: string, branchId?: string) =>
  see("the day's deliveries", () => listSchedulingDeliveriesTodayApiV1TenantsTenantIdSchedulingRoutesTodayGet(tenantId, { day, ...withBranch(branchId) })).then((found) => found.deliveries);

export const fetchRoutes = (tenantId: string, day: string, branchId?: string) =>
  see("the routes", () => listSchedulingRoutesApiV1TenantsTenantIdSchedulingRoutesGet(tenantId, { day, ...withBranch(branchId) })).then((found) => found.routes);

export const planRoute = (tenantId: string, day: string, resourceId: string) => plan("planning routes", () => planSchedulingRouteApiV1TenantsTenantIdSchedulingRoutesPost(tenantId, { day, resource_id: resourceId }));

export const cancelRoute = (tenantId: string, routeId: string) => plan("cancelling routes", () => cancelSchedulingRouteApiV1TenantsTenantIdSchedulingRoutesRouteIdCancelPost(tenantId, routeId));

export const addStops = (tenantId: string, routeId: string, appointmentIds: string[]) =>
  plan("putting deliveries on a route", () => addSchedulingRouteStopsApiV1TenantsTenantIdSchedulingRoutesRouteIdStopsPost(tenantId, routeId, { appointment_ids: appointmentIds }));

export const moveStop = (tenantId: string, stopId: string, direction: "up" | "down") =>
  plan("ordering a route", () => moveSchedulingStopApiV1TenantsTenantIdSchedulingStopsStopIdMovePost(tenantId, stopId, { direction }));

export const removeStop = (tenantId: string, stopId: string) => plan("taking stops off a route", () => removeSchedulingStopApiV1TenantsTenantIdSchedulingStopsStopIdRemovePost(tenantId, stopId));

export const timeRoute = (tenantId: string, routeId: string) => plan("working out drive times", () => timeSchedulingRouteApiV1TenantsTenantIdSchedulingRoutesRouteIdTimesPost(tenantId, routeId));

export const fetchProposal = (tenantId: string, routeId: string) => see("the suggested order", () => getSchedulingRouteProposalApiV1TenantsTenantIdSchedulingRoutesRouteIdProposalGet(tenantId, routeId));

export const takeProposal = (tenantId: string, routeId: string, stopIds: string[]) =>
  plan("ordering a route", () => takeSchedulingRouteProposalApiV1TenantsTenantIdSchedulingRoutesRouteIdProposalTakePost(tenantId, routeId, { stop_ids: stopIds }));

export const importFeed = (tenantId: string, day: string) => plan("bringing in planned routes", () => importSchedulingRouteFeedApiV1TenantsTenantIdSchedulingRoutesFeedPost(tenantId, { day })).then((found) => found.lines);

/** A picture of a part of the map to draw the technicians on, as a data URL. Only the box
 *  goes to the map provider; the API answers "not set up" until it is connected. */
export const fetchMapPicture = (tenantId: string, box: { west: number; south: number; east: number; north: number }, width = 1000, height = 320) =>
  see("the map", () => getSchedulingMapPictureApiV1TenantsTenantIdSchedulingMapPictureGet(tenantId, { ...box, width, height })).then(
    (found) => `data:${found.content_type};base64,${found.data}`,
  );

export const fetchPositions = (tenantId: string) => see("where technicians are", () => listSchedulingPositionsApiV1TenantsTenantIdSchedulingPositionsGet(tenantId)).then((found) => found.positions);

export const fetchSuggestions = (tenantId: string, appointmentId: string) =>
  see("who could take it", () => listSchedulingSuggestionsApiV1TenantsTenantIdSchedulingAppointmentsAppointmentIdSuggestionsGet(tenantId, appointmentId)).then((found) => found.suggestions);

export const reassignAppointment = (tenantId: string, appointmentId: string, resourceId: string, reason: string) =>
  book("giving appointments to someone else", () => reassignSchedulingAppointmentApiV1TenantsTenantIdSchedulingAppointmentsAppointmentIdReassignPost(tenantId, appointmentId, { resource_id: resourceId, reason }));

export const removeBlockEveryYear = (tenantId: string, blockId: string) =>
  settings("removing holidays", () => removeSchedulingBlockApiV1TenantsTenantIdSchedulingBlocksBlockIdRemovePost(tenantId, blockId, { every_year: true }));

export const fetchHourRules = (tenantId: string, owner: Owner, ownerId: string) =>
  see("the repeating hours", () => listSchedulingHourRulesApiV1TenantsTenantIdSchedulingOwnerOwnerIdHourRulesGet(tenantId, owner, ownerId)).then((found) => found.rules);

export const addHourRule = (tenantId: string, owner: Owner, ownerId: string, rule: HourRuleInput) =>
  settings("changing working hours", () => addSchedulingHourRuleApiV1TenantsTenantIdSchedulingOwnerOwnerIdHourRulesPost(tenantId, owner, ownerId, rule));

export const endHourRule = (tenantId: string, ruleId: string, lastDay: string) =>
  settings("changing working hours", () => endSchedulingHourRuleApiV1TenantsTenantIdSchedulingHourRulesRuleIdEndPost(tenantId, ruleId, { last_day: lastDay }));

export const previewSplit = (tenantId: string, ruleId: string, split: HourSplit) =>
  see("what the change leaves out", () => previewSchedulingHourSplitApiV1TenantsTenantIdSchedulingHourRulesRuleIdSplitPreviewPost(tenantId, ruleId, split)).then((found) => found.clashes);

export const splitHourRule = (tenantId: string, ruleId: string, split: HourSplit) =>
  settings("changing working hours", () => splitSchedulingHourRuleApiV1TenantsTenantIdSchedulingHourRulesRuleIdSplitPost(tenantId, ruleId, split));

export const fetchHourExceptions = (tenantId: string, owner: Owner, ownerId: string, firstDay: string, lastDay: string) =>
  see("the one-day changes", () => listSchedulingHourExceptionsApiV1TenantsTenantIdSchedulingOwnerOwnerIdHourExceptionsGet(tenantId, owner, ownerId, { first_day: firstDay, last_day: lastDay })).then(
    (found) => found.exceptions,
  );

export const addHourException = (tenantId: string, owner: Owner, ownerId: string, change: HourExceptionInput) =>
  settings("changing working hours", () => addSchedulingHourExceptionApiV1TenantsTenantIdSchedulingOwnerOwnerIdHourExceptionsPost(tenantId, owner, ownerId, change));

export const removeHourException = (tenantId: string, exceptionId: string) =>
  settings("changing working hours", () => removeSchedulingHourExceptionApiV1TenantsTenantIdSchedulingHourExceptionsExceptionIdRemovePost(tenantId, exceptionId));

/** The Monday of the week a day falls in (YYYY-MM-DD). */
export function mondayOf(day: string): string {
  const at = new Date(`${day}T12:00:00Z`);
  const back = (at.getUTCDay() + 6) % 7;
  at.setUTCDate(at.getUTCDate() - back);
  return at.toISOString().slice(0, 10);
}

/** The days of a month view: from the Monday on or before the 1st to the Sunday on or after the last day. */
export function monthDays(month: string): string[] {
  const first = `${month.slice(0, 7)}-01`;
  const start = new Date(`${mondayOf(first)}T12:00:00Z`);
  const next = new Date(`${first}T12:00:00Z`);
  next.setUTCMonth(next.getUTCMonth() + 1);
  next.setUTCDate(0);
  const last = next.toISOString().slice(0, 10);
  const days: string[] = [];
  for (let at = start; ; at = new Date(at.getTime() + 86_400_000)) {
    const day = at.toISOString().slice(0, 10);
    days.push(day);
    if (day >= last && at.getUTCDay() === 0) break;
  }
  return days;
}

/** Counts by day, from the calendar's rows. */
export function countsByDay(rows: { day: string; status: string; count: number }[]): Record<string, Record<string, number>> {
  const out: Record<string, Record<string, number>> = {};
  for (const row of rows) {
    const day = (out[row.day] ??= {});
    day[row.status] = (day[row.status] ?? 0) + row.count;
  }
  return out;
}

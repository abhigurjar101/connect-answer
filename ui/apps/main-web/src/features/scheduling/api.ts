import {
  changeSchedulingBlockApiV1TenantsTenantIdSchedulingBlocksBlockIdPut,
  type SchedulingBlockChangeBody,
  addSchedulingBlockApiV1TenantsTenantIdSchedulingBlocksPost,
  addSchedulingResourceApiV1TenantsTenantIdSchedulingResourcesPost,
  addSchedulingTypeApiV1TenantsTenantIdSchedulingTypesPost,
  assignSchedulingAppointmentApiV1TenantsTenantIdSchedulingAppointmentsAppointmentIdAssignPost,
  bookSchedulingAppointmentApiV1TenantsTenantIdSchedulingAppointmentsPost,
  changeSchedulingResourceApiV1TenantsTenantIdSchedulingResourcesResourceIdPut,
  changeSchedulingTypeApiV1TenantsTenantIdSchedulingTypesTypeIdPut,
  deactivateSchedulingResourceApiV1TenantsTenantIdSchedulingResourcesResourceIdDeactivatePost,
  getSchedulingAppointmentApiV1TenantsTenantIdSchedulingAppointmentsAppointmentIdGet,
  getSchedulingAppointmentHistoryApiV1TenantsTenantIdSchedulingAppointmentsAppointmentIdHistoryGet,
  getSchedulingBranchHoursApiV1TenantsTenantIdSchedulingBranchesBranchIdHoursGet,
  getSchedulingResourceHoursApiV1TenantsTenantIdSchedulingResourcesResourceIdHoursGet,
  getSchedulingSettingsApiV1TenantsTenantIdSchedulingSettingsGet,
  listSchedulingAppointmentsApiV1TenantsTenantIdSchedulingAppointmentsGet,
  listSchedulingBlocksApiV1TenantsTenantIdSchedulingBlocksGet,
  listSchedulingResourcesApiV1TenantsTenantIdSchedulingResourcesGet,
  listSchedulingSlotsApiV1TenantsTenantIdSchedulingSlotsGet,
  listSchedulingTypesApiV1TenantsTenantIdSchedulingTypesGet,
  moveSchedulingAppointmentApiV1TenantsTenantIdSchedulingAppointmentsAppointmentIdStatusPost,
  reactivateSchedulingResourceApiV1TenantsTenantIdSchedulingResourcesResourceIdReactivatePost,
  removeSchedulingBlockApiV1TenantsTenantIdSchedulingBlocksBlockIdRemovePost,
  rescheduleSchedulingAppointmentApiV1TenantsTenantIdSchedulingAppointmentsAppointmentIdReschedulePost,
  saveSchedulingSettingsApiV1TenantsTenantIdSchedulingSettingsPut,
  setSchedulingBranchHoursApiV1TenantsTenantIdSchedulingBranchesBranchIdHoursPut,
  setSchedulingResourceHoursApiV1TenantsTenantIdSchedulingResourcesResourceIdHoursPut,
  type SchedulingAppointmentModel,
  type SchedulingBlockBody,
  type SchedulingBlockModel,
  type SchedulingBookBody,
  type SchedulingIntervalModel,
  type SchedulingMoveBody,
  type SchedulingMoveModel,
  type SchedulingResourceBody,
  type SchedulingResourceModel,
  type SchedulingSettingsModel,
  type SchedulingSlotModel,
  type SchedulingTypeBody,
  type SchedulingTypeModel,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { only, type Page } from "../records/hooks";

/** The scheduling screens' calls: resources, their hours and time off, appointment types,
 *  free slots and appointments on any record. */

export type Resource = SchedulingResourceModel;
export type ResourceInput = SchedulingResourceBody;
export type Interval = SchedulingIntervalModel;
export type Block = SchedulingBlockModel;
export type BlockInput = SchedulingBlockBody;
export type BlockChange = SchedulingBlockChangeBody;
export type AppointmentType = SchedulingTypeModel;
export type TypeInput = SchedulingTypeBody;
export type Slot = SchedulingSlotModel;
export type Appointment = SchedulingAppointmentModel;
export type Booking = SchedulingBookBody;
export type AppointmentMove = SchedulingMoveModel;
export type MoveTo = SchedulingMoveBody["to"];
export type SchedulingSettings = SchedulingSettingsModel;

export const APPOINTMENT_STATUS: Record<string, string> = {
  requested: "Requested",
  booked: "Booked",
  confirmed: "Confirmed",
  en_route: "On the way",
  done: "Done",
  cancelled: "Cancelled",
  no_show: "No-show",
  rescheduled: "Rescheduled",
};

/** The moves a person makes from each status (the module's `MOVES`, less rescheduling,
 *  which has its own route). Cancelling and a no-show need a reason. */
export const NEXT: Record<string, MoveTo[]> = {
  requested: ["confirmed", "cancelled"],
  booked: ["confirmed", "en_route", "done", "cancelled", "no_show"],
  confirmed: ["en_route", "done", "cancelled", "no_show"],
  en_route: ["done", "no_show", "cancelled"],
};
export const NEEDS_REASON: string[] = ["cancelled", "no_show"];

export const RESOURCE_KIND: Record<string, string> = { person: "Person", vehicle: "Vehicle", room: "Room", team: "Team" };
export const MODE: Record<string, string> = { in_person: "In person", delivery: "Delivery", phone: "Phone", video: "Video" };
export const WEEKDAY = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

const see = <T>(what: string, call: () => Promise<T>) => guarded("scheduling.see", what, call);
const book = <T>(what: string, call: () => Promise<T>) => guarded("scheduling.change", what, call);
const settings = <T>(what: string, call: () => Promise<T>) => guarded("scheduling.settings.change", what, call);

export const fetchResources = (
  tenantId: string,
  search: { branch_id?: string; kind?: string; include_inactive?: boolean; limit?: number; offset?: number } = {},
): Promise<Page<Resource>> =>
  see("the resources", () =>
    listSchedulingResourcesApiV1TenantsTenantIdSchedulingResourcesGet(tenantId, only({ ...search }) as Parameters<typeof listSchedulingResourcesApiV1TenantsTenantIdSchedulingResourcesGet>[1]),
  ).then((found) => ({ rows: found.resources, total: found.total }));

export const addResource = (tenantId: string, resource: ResourceInput) => settings("adding resources", () => addSchedulingResourceApiV1TenantsTenantIdSchedulingResourcesPost(tenantId, resource));

export const saveResource = (tenantId: string, id: string, resource: Omit<ResourceInput, "kind">) =>
  settings("changing resources", () => changeSchedulingResourceApiV1TenantsTenantIdSchedulingResourcesResourceIdPut(tenantId, id, resource));

export const setResourceActive = (tenantId: string, id: string, active: boolean) =>
  settings(active ? "reactivating resources" : "deactivating resources", () =>
    active
      ? reactivateSchedulingResourceApiV1TenantsTenantIdSchedulingResourcesResourceIdReactivatePost(tenantId, id)
      : deactivateSchedulingResourceApiV1TenantsTenantIdSchedulingResourcesResourceIdDeactivatePost(tenantId, id),
  );

/** A resource's working week, or a branch's when `branch` is set. */
export const fetchHours = (tenantId: string, id: string, branch = false) =>
  see("the working hours", () =>
    branch ? getSchedulingBranchHoursApiV1TenantsTenantIdSchedulingBranchesBranchIdHoursGet(tenantId, id) : getSchedulingResourceHoursApiV1TenantsTenantIdSchedulingResourcesResourceIdHoursGet(tenantId, id),
  ).then((found) => found.intervals);

export const saveHours = (tenantId: string, id: string, intervals: Interval[], branch = false) =>
  settings("changing working hours", () =>
    branch
      ? setSchedulingBranchHoursApiV1TenantsTenantIdSchedulingBranchesBranchIdHoursPut(tenantId, id, { intervals })
      : setSchedulingResourceHoursApiV1TenantsTenantIdSchedulingResourcesResourceIdHoursPut(tenantId, id, { intervals }),
  ).then((found) => found.intervals);

export const fetchBlocks = (tenantId: string, starts: string, ends: string) =>
  see("the holidays and time off", () => listSchedulingBlocksApiV1TenantsTenantIdSchedulingBlocksGet(tenantId, { starts, ends })).then((found) => found.blocks);

/** Adds a holiday or time off. `booked` names the appointments it now overlaps. */
export const addBlock = (tenantId: string, block: BlockInput) => settings("adding holidays and time off", () => addSchedulingBlockApiV1TenantsTenantIdSchedulingBlocksPost(tenantId, block));

/** Time off at other times or with another note; the old one is kept, marked removed. */
export const changeBlock = (tenantId: string, id: string, change: BlockChange) =>
  settings("changing time off", () => changeSchedulingBlockApiV1TenantsTenantIdSchedulingBlocksBlockIdPut(tenantId, id, change));

export const removeBlock = (tenantId: string, id: string) => settings("removing holidays and time off", () => removeSchedulingBlockApiV1TenantsTenantIdSchedulingBlocksBlockIdRemovePost(tenantId, id));

export const fetchTypes = (tenantId: string, includeInactive = false) =>
  see("the appointment types", () => listSchedulingTypesApiV1TenantsTenantIdSchedulingTypesGet(tenantId, includeInactive ? { include_inactive: true } : undefined)).then((found) => found.types);

export const addType = (tenantId: string, type: TypeInput) => settings("adding appointment types", () => addSchedulingTypeApiV1TenantsTenantIdSchedulingTypesPost(tenantId, type));

export const saveType = (tenantId: string, id: string, type: Omit<TypeInput, "code"> & { active?: boolean }) =>
  settings("changing appointment types", () => changeSchedulingTypeApiV1TenantsTenantIdSchedulingTypesTypeIdPut(tenantId, id, type));

export const fetchSlots = (
  tenantId: string,
  search: { type_id: string; first_day: string; last_day: string; branch_id?: string; resource_id?: string; limit?: number; offset?: number },
): Promise<Page<Slot>> =>
  see("the free slots", () =>
    listSchedulingSlotsApiV1TenantsTenantIdSchedulingSlotsGet(tenantId, {
      type_id: search.type_id,
      first_day: search.first_day,
      last_day: search.last_day,
      ...only({ branch_id: search.branch_id, resource_id: search.resource_id, limit: search.limit, offset: search.offset }),
    }),
  ).then((found) => ({ rows: found.slots, total: found.total }));

export interface AppointmentSearch {
  starts?: string;
  ends?: string;
  status?: string;
  resource_id?: string;
  branch_id?: string;
  record_type?: string;
  record_id?: string;
  order_id?: string;
  contact_id?: string;
  limit?: number;
  offset?: number;
}

export const fetchAppointments = (tenantId: string, search: AppointmentSearch): Promise<Page<Appointment>> =>
  see("the appointments", () => listSchedulingAppointmentsApiV1TenantsTenantIdSchedulingAppointmentsGet(
      tenantId,
      only({ ...search }) as Parameters<typeof listSchedulingAppointmentsApiV1TenantsTenantIdSchedulingAppointmentsGet>[1],
    )).then((found) => ({
    rows: found.appointments,
    total: found.total,
  }));

export const fetchAppointment = (tenantId: string, id: string) => see("this appointment", () => getSchedulingAppointmentApiV1TenantsTenantIdSchedulingAppointmentsAppointmentIdGet(tenantId, id));

export const fetchAppointmentHistory = (tenantId: string, id: string) =>
  see("the appointment's history", () => getSchedulingAppointmentHistoryApiV1TenantsTenantIdSchedulingAppointmentsAppointmentIdHistoryGet(tenantId, id)).then((found) => found.moves);

export const bookAppointment = (tenantId: string, booking: Booking) => book("booking appointments", () => bookSchedulingAppointmentApiV1TenantsTenantIdSchedulingAppointmentsPost(tenantId, booking));

export const moveAppointment = (tenantId: string, id: string, to: MoveTo, reason: string) =>
  book("moving appointments", () => moveSchedulingAppointmentApiV1TenantsTenantIdSchedulingAppointmentsAppointmentIdStatusPost(tenantId, id, reason ? { to, reason } : { to }));

export const assignAppointment = (tenantId: string, id: string, resourceId: string) =>
  book("assigning appointments", () => assignSchedulingAppointmentApiV1TenantsTenantIdSchedulingAppointmentsAppointmentIdAssignPost(tenantId, id, { resource_id: resourceId }));

/** Books the new time first; the old appointment becomes rescheduled. */
export const rescheduleAppointment = (tenantId: string, id: string, startsAt: string, reason: string, resourceId: string | null) =>
  book("rescheduling appointments", () =>
    rescheduleSchedulingAppointmentApiV1TenantsTenantIdSchedulingAppointmentsAppointmentIdReschedulePost(tenantId, id, { starts_at: startsAt, reason, resource_id: resourceId }),
  );

export const fetchSettings = (tenantId: string) => see("the scheduling settings", () => getSchedulingSettingsApiV1TenantsTenantIdSchedulingSettingsGet(tenantId));

export const saveSettings = (tenantId: string, value: SchedulingSettings) =>
  settings("changing the scheduling settings", () => saveSchedulingSettingsApiV1TenantsTenantIdSchedulingSettingsPut(tenantId, value));

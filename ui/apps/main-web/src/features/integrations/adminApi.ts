import {
  addIntegrationsMailboxApiV1TenantsTenantIdIntegrationsMailboxesPost,
  changeIntegrationsMailboxApiV1TenantsTenantIdIntegrationsMailboxesMailboxIdPut,
  getIntegrationsLogSettingsApiV1TenantsTenantIdIntegrationsLogSettingsGet,
  listIntegrationsCallsApiV1TenantsTenantIdIntegrationsLogGet,
  listIntegrationsMailboxesApiV1TenantsTenantIdIntegrationsMailboxesGet,
  saveIntegrationsLogSettingsApiV1TenantsTenantIdIntegrationsLogSettingsPut,
  switchIntegrationsMailboxApiV1TenantsTenantIdIntegrationsMailboxesMailboxIdSwitchPost,
  testIntegrationsMailboxApiV1TenantsTenantIdIntegrationsMailboxesMailboxIdTestPost,
  type IntegrationsCallLogResponse,
  type IntegrationsLoggedCallModel,
  type IntegrationsMailboxAddBody,
  type IntegrationsMailboxModel,
} from "@connect/api-contracts";

import { guarded } from "../../lib/access";
import { only } from "../records/hooks";

/** The mailboxes an organization sets up and the log of calls to outside services. No
 *  password or secret is ever sent from here. */

export type Mailbox = IntegrationsMailboxModel;
export type MailboxInput = IntegrationsMailboxAddBody;
export type LoggedCall = IntegrationsLoggedCallModel;

export const CHECK_STATE: Record<string, string> = {
  never: "Not tested yet",
  ok: "Working",
  failed: "Failed",
  not_set_up: "Not set up",
};

const see = <T>(what: string, call: () => Promise<T>) => guarded("integrations.see", what, call);
const settings = <T>(what: string, call: () => Promise<T>) => guarded("integrations.settings.change", what, call);
const log = <T>(what: string, call: () => Promise<T>) => guarded("integrations.log.see", what, call);

export const fetchMailboxes = (tenantId: string) => see("the mailboxes", () => listIntegrationsMailboxesApiV1TenantsTenantIdIntegrationsMailboxesGet(tenantId));

export const addMailbox = (tenantId: string, input: MailboxInput) =>
  settings("adding mailboxes", () => addIntegrationsMailboxApiV1TenantsTenantIdIntegrationsMailboxesPost(tenantId, { ...input, address: input.address.trim(), folder: (input.folder ?? "").trim() }));

export const changeMailboxFolder = (tenantId: string, id: string, folder: string) =>
  settings("changing mailboxes", () => changeIntegrationsMailboxApiV1TenantsTenantIdIntegrationsMailboxesMailboxIdPut(tenantId, id, { folder: folder.trim() }));

export const testMailbox = (tenantId: string, id: string) => settings("testing mailboxes", () => testIntegrationsMailboxApiV1TenantsTenantIdIntegrationsMailboxesMailboxIdTestPost(tenantId, id));

export const switchMailbox = (tenantId: string, id: string, enabled: boolean) =>
  settings("switching mailboxes on or off", () => switchIntegrationsMailboxApiV1TenantsTenantIdIntegrationsMailboxesMailboxIdSwitchPost(tenantId, id, { enabled }));

export interface CallSearch {
  vendor?: string;
  outcome?: string;
  correlation_id?: string;
  since?: string;
  until?: string;
  offset?: number;
  limit?: number;
}

export const fetchCalls = (tenantId: string, search: CallSearch): Promise<IntegrationsCallLogResponse> =>
  log("the integration log", () => listIntegrationsCallsApiV1TenantsTenantIdIntegrationsLogGet(tenantId, only({ ...search })));

export const fetchLogSettings = (tenantId: string) => log("the integration log", () => getIntegrationsLogSettingsApiV1TenantsTenantIdIntegrationsLogSettingsGet(tenantId));

export const saveLogSettings = (tenantId: string, keepDays: number) =>
  settings("changing how long the log is kept", () => saveIntegrationsLogSettingsApiV1TenantsTenantIdIntegrationsLogSettingsPut(tenantId, { keep_days: keepDays }));

/** A date (yyyy-mm-dd) as the start of that day, or the start of the next, in UTC. */
export function dayStart(value: string, next = false): string {
  if (!value) return "";
  const day = new Date(`${value}T00:00:00Z`);
  if (next) day.setUTCDate(day.getUTCDate() + 1);
  return day.toISOString();
}

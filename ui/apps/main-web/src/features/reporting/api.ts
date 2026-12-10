import { errorFromBody } from "@connect/api-client";
import {
  addDashboardApiV1TenantsTenantIdReportingDashboardsPost,
  addReportViewApiV1TenantsTenantIdReportingViewsPost,
  changeDashboardApiV1TenantsTenantIdReportingDashboardsDashboardIdPut,
  changeReportViewApiV1TenantsTenantIdReportingViewsViewIdPut,
  getDashboardApiV1TenantsTenantIdReportingDashboardsDashboardIdGet,
  getDashboardValuesApiV1TenantsTenantIdReportingDashboardsDashboardIdValuesGet,
  getReportApiV1TenantsTenantIdReportingReportsReportIdGet,
  getReportViewApiV1TenantsTenantIdReportingViewsViewIdGet,
  listDashboardsApiV1TenantsTenantIdReportingDashboardsGet,
  listReportsApiV1TenantsTenantIdReportingReportsGet,
  listReportViewsApiV1TenantsTenantIdReportingViewsGet,
  removeDashboardApiV1TenantsTenantIdReportingDashboardsDashboardIdDelete,
  removeReportViewApiV1TenantsTenantIdReportingViewsViewIdDelete,
  runReportApiV1TenantsTenantIdReportingReportsReportIdRunPost,
  type DashboardModel,
  type DashboardValuesModel,
  type ListDashboardsApiV1TenantsTenantIdReportingDashboardsGetParams,
  type ListReportViewsApiV1TenantsTenantIdReportingViewsGetParams,
  type ReportColumnModel,
  type ReportModel,
  type ReportParamModel,
  type ReportRunResponse,
  type SavedViewModel,
  type TileModel,
  type TileValueModel,
} from "@connect/api-contracts";
import { BFF_CSRF_HEADER } from "@connect/auth-core";

import { guarded } from "../../lib/access";
import { api, apiCall } from "../../lib/api";
import { only, type Page } from "../records/hooks";

/**
 * The reports screens' calls. The browser never builds a query: it sends a report's id,
 * the values of the parameters the registry declares (as text), a choice of the report's
 * own columns and one of them to sort by. The owner module runs its own query.
 */

export type Report = ReportModel;
export type ReportParam = ReportParamModel;
export type ReportColumn = ReportColumnModel;
export type RunResult = ReportRunResponse;
export type Row = RunResult["rows"][number];
export type SavedView = SavedViewModel;
export type Dashboard = DashboardModel;
export type DashboardValues = DashboardValuesModel;
export type Tile = TileModel;
export type TileValue = TileValueModel;

/** What a run asks for. */
export interface RunAsk {
  params: Record<string, string>;
  columns: string[];
  /** A shown column's name, or "" for the report's own order. */
  sort: string;
  descending: boolean;
  /** Drill-down: only rows whose column shows exactly this text. */
  match?: Record<string, string>;
}

export type ExportFormat = "csv" | "xlsx" | "pdf";
export const EXPORT_FORMATS: { value: ExportFormat; label: string }[] = [
  { value: "csv", label: "CSV" },
  { value: "xlsx", label: "Excel" },
  { value: "pdf", label: "PDF" },
];

export const OWNER: Record<string, string> = {
  orders: "Orders",
  workqueue: "Work queue",
  scheduling: "Scheduling",
  inventory: "Inventory",
  billing: "Billing",
  resupply: "Resupply",
  compliance: "Compliance",
  crm: "CRM",
  payables: "Payables",
};

/** How many rows a page of a report shows (the route allows up to 500). */
export const REPORT_PAGE = 100;

const see = <T>(what: string, call: () => Promise<T>) => guarded("reporting.see", what, call);
const exporting = <T>(what: string, call: () => Promise<T>) => guarded("reporting.export", what, call);
const boards = <T>(what: string, call: () => Promise<T>) => guarded("reporting.dashboards.change", what, call);

/** Only the parameters the report declares, with a value. Nothing else is ever sent. */
export function paramsFor(report: Pick<Report, "params">, values: Record<string, string>): Record<string, string> {
  const sent: Record<string, string> = {};
  for (const param of report.params) {
    const value = (values[param.name] ?? "").trim();
    if (value) sent[param.name] = value;
  }
  return sent;
}

/** The required parameters with no value, by label. */
export const missing = (report: Pick<Report, "params">, values: Record<string, string>): string[] => report.params.filter((param) => param.required && !(values[param.name] ?? "").trim()).map((param) => param.label);

/** The run body: the declared parameters, the chosen columns among the report's own (all
 *  when none or every one is chosen), and the sort when it is one of them. */
export function runBody(report: Report, ask: RunAsk) {
  const own = report.columns.map((column) => column.name);
  const columns = ask.columns.filter((name) => own.includes(name));
  const body: { params: Record<string, string>; columns?: string[]; sort?: string; descending?: boolean; match?: Record<string, string> } = { params: paramsFor(report, ask.params) };
  const match = Object.fromEntries(Object.entries(ask.match ?? {}).filter(([name]) => own.includes(name)));
  if (Object.keys(match).length) body.match = match;
  if (columns.length && columns.length < own.length) body.columns = columns;
  const shown = body.columns ?? own;
  if (ask.sort && shown.includes(ask.sort)) {
    body.sort = ask.sort;
    body.descending = ask.descending;
  }
  return body;
}

/* ---------- reports ---------- */

export const fetchReports = (tenantId: string) => see("the reports", () => listReportsApiV1TenantsTenantIdReportingReportsGet(tenantId));

export const fetchReport = (tenantId: string, id: string) => see("this report", () => getReportApiV1TenantsTenantIdReportingReportsReportIdGet(tenantId, id));

export const runReport = (tenantId: string, report: Report, ask: RunAsk, offset: number, limit = REPORT_PAGE) =>
  see("running this report", () => runReportApiV1TenantsTenantIdReportingReportsReportIdRunPost(tenantId, report.id, runBody(report, ask), offset ? { limit, offset } : { limit }));

const ACCEPT: Record<ExportFormat, string> = {
  csv: "text/csv",
  xlsx: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  pdf: "application/pdf",
};

/** The whole report as a CSV, Excel or PDF file, made by the server (cells cannot start a
 *  formula, money in major units). Read as a file, since the generated client reads only
 *  JSON. */
export const exportReport = (tenantId: string, report: Report, ask: RunAsk, format: ExportFormat = "csv"): Promise<{ name: string; blob: Blob }> =>
  exporting("exporting reports", async () => {
    const query = format === "csv" ? "" : `?format=${format}`;
    const response = await fetch(api.url(`/tenants/${tenantId}/reporting/reports/${encodeURIComponent(report.id)}/export${query}`), {
      method: "POST",
      credentials: "include",
      headers: { accept: ACCEPT[format], "content-type": "application/json", ...BFF_CSRF_HEADER },
      body: JSON.stringify(runBody(report, ask)),
    });
    if (!response.ok) {
      let body: unknown;
      try {
        body = await response.json();
      } catch {
        body = undefined;
      }
      throw errorFromBody(response.status, body, { correlationId: response.headers.get("x-request-id") ?? undefined });
    }
    const named = /filename="([^"]+)"/.exec(response.headers.get("content-disposition") ?? "");
    return { name: named?.[1] ?? `${report.id.replace(/\./g, "-")}.${format}`, blob: await response.blob() };
  });

/** Hands the person the file. */
export function saveFile(file: { name: string; blob: Blob }) {
  const url = URL.createObjectURL(file.blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = file.name;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/* ---------- saved views ---------- */

export interface ViewSearch {
  q?: string;
  report_id?: string;
  updated_from?: string;
  updated_to?: string;
  sort?: string;
  limit?: number;
  offset?: number;
}

export const fetchViews = (tenantId: string, search: ViewSearch = {}): Promise<Page<SavedView>> =>
  see("your saved views", () => listReportViewsApiV1TenantsTenantIdReportingViewsGet(tenantId, only({ ...search }) as ListReportViewsApiV1TenantsTenantIdReportingViewsGetParams)).then((found) => ({ rows: found.views, total: found.total }));

export const fetchView = (tenantId: string, id: string) => see("this saved view", () => getReportViewApiV1TenantsTenantIdReportingViewsViewIdGet(tenantId, id));

const viewBody = (report: Report, ask: RunAsk) => {
  const body = runBody(report, ask);
  return { params: body.params, columns: body.columns ?? [], sort: body.sort ?? "", descending: body.descending ?? false };
};

export const addView = (tenantId: string, report: Report, name: string, ask: RunAsk) =>
  see("saving views", () => addReportViewApiV1TenantsTenantIdReportingViewsPost(tenantId, { report_id: report.id, name: name.trim(), ...viewBody(report, ask) }));

export const saveView = (tenantId: string, id: string, report: Report, name: string, ask: RunAsk) =>
  see("saving views", () => changeReportViewApiV1TenantsTenantIdReportingViewsViewIdPut(tenantId, id, { name: name.trim(), ...viewBody(report, ask) }));

export const removeView = (tenantId: string, id: string) => see("removing views", () => removeReportViewApiV1TenantsTenantIdReportingViewsViewIdDelete(tenantId, id));

/** A saved view as what a run asks for. */
export const askOf = (view: SavedView): RunAsk => ({ params: { ...view.params }, columns: [...view.columns], sort: view.sort, descending: view.descending });

/* ---------- dashboards ---------- */

export interface DashboardSearch {
  q?: string;
  updated_from?: string;
  updated_to?: string;
  sort?: string;
  limit?: number;
  offset?: number;
}

export const fetchDashboards = (tenantId: string, search: DashboardSearch = {}): Promise<Page<Dashboard>> =>
  see("the dashboards", () => listDashboardsApiV1TenantsTenantIdReportingDashboardsGet(tenantId, only({ ...search }) as ListDashboardsApiV1TenantsTenantIdReportingDashboardsGetParams)).then((found) => ({ rows: found.dashboards, total: found.total }));

export const fetchDashboard = (tenantId: string, id: string) => see("this dashboard", () => getDashboardApiV1TenantsTenantIdReportingDashboardsDashboardIdGet(tenantId, id));

/** The counters of each tile, each run with the viewer's own permissions. */
export const fetchDashboardValues = (tenantId: string, id: string) => see("the dashboard's counters", () => getDashboardValuesApiV1TenantsTenantIdReportingDashboardsDashboardIdValuesGet(tenantId, id));

const tileBody = (tile: Tile): Tile => ({ report_id: tile.report_id, title: (tile.title ?? "").trim(), params: Object.fromEntries(Object.entries(tile.params ?? {}).filter(([, value]) => String(value).trim())) });

export const addDashboard = (tenantId: string, name: string, shared: boolean) => boards("making dashboards", () => addDashboardApiV1TenantsTenantIdReportingDashboardsPost(tenantId, { name: name.trim(), shared, tiles: [] }));

/** Changes a dashboard: its name, whether it is shared, and every tile in order. */
export const saveDashboard = (tenantId: string, dashboard: Pick<Dashboard, "id" | "name" | "shared" | "tiles">) =>
  boards("changing dashboards", () => changeDashboardApiV1TenantsTenantIdReportingDashboardsDashboardIdPut(tenantId, dashboard.id, { name: dashboard.name.trim(), shared: dashboard.shared, tiles: dashboard.tiles.map(tileBody) }));

export const removeDashboard = (tenantId: string, id: string) => boards("removing dashboards", () => removeDashboardApiV1TenantsTenantIdReportingDashboardsDashboardIdDelete(tenantId, id));

/** A tile's whole count: the sum of its buckets. */
export const tileTotal = (tile: Pick<TileValue, "buckets">) => tile.buckets.reduce((sum, bucket) => sum + bucket.value, 0);

/* ---------- trends and Power BI ---------- */

export interface Trend {
  report_id: string;
  title: string;
  days: string[];
  buckets: string[];
  values: Record<string, number[]>;
}

export const fetchTrend = (tenantId: string, reportId: string, days: number) =>
  see("this report's trend", () => apiCall<Trend>(`/tenants/${tenantId}/reporting/reports/${encodeURIComponent(reportId)}/trend?days=${days}`));

export interface BiReport {
  report_id: string;
  name: string;
}

export interface BiEmbed {
  report_id: string;
  embed_url: string;
  token: string;
  expires_at: string;
}

export const fetchBiReports = (tenantId: string) => see("the Power BI reports", () => apiCall<{ set_up: boolean; reports: BiReport[] }>(`/tenants/${tenantId}/reporting/bi/reports`));

export const embedBiReport = (tenantId: string, reportId: string) =>
  see("this Power BI report", () => apiCall<BiEmbed>(`/tenants/${tenantId}/reporting/bi/reports/${encodeURIComponent(reportId)}/embed`, { method: "POST" }));

/** Whether the owner's Smarten BI server is connected; `needs_owner_account` says why not. */
export interface SmartenStatus {
  set_up: boolean;
  needs_owner_account: string;
}

export interface SmartenUser {
  user_id: string;
  username: string;
  name: string;
}

export const fetchSmartenStatus = (tenantId: string) => see("the Smarten setup", () => apiCall<SmartenStatus>(`/tenants/${tenantId}/reporting/smarten/status`));

/** Sends people to Smarten (the old User Sync). Answers "not set up" until it is connected. */
export const syncSmarten = (tenantId: string, users: SmartenUser[]) =>
  see("sending people to Smarten", () => apiCall<{ synced: number }>(`/tenants/${tenantId}/reporting/smarten/sync`, { method: "POST", body: { users } }));

/** A drill-down link from a dashboard bucket to the report's rows behind it. */
export function drillPath(report: Pick<Report, "id" | "counter_bucket">, bucket: string, params: Record<string, string>): string {
  const query = new URLSearchParams();
  for (const [name, value] of Object.entries(params)) if (String(value).trim()) query.set(`p.${name}`, String(value));
  if (report.counter_bucket) query.set(`match.${report.counter_bucket}`, bucket);
  return `/app/reports/${encodeURIComponent(report.id)}?${query.toString()}`;
}

/** The values and drill-down a report link carries (`p.<param>`, `match.<column>`). */
export function askFromQuery(report: Report, query: URLSearchParams): { params: Record<string, string>; match: Record<string, string> } {
  const params: Record<string, string> = {};
  const match: Record<string, string> = {};
  for (const param of report.params) {
    const value = query.get(`p.${param.name}`);
    if (value) params[param.name] = value;
  }
  for (const column of report.columns) {
    const value = query.get(`match.${column.name}`);
    if (value !== null) match[column.name] = value;
  }
  return { params, match };
}

import type { ClassicPage } from "../../../registry/types";
import { ADMIN_BASE, ADMIN_CRUMBS } from "../shared";

const setup = () => import("./SetupPages");
const bi = () => import("./BiPages");

/** The "Other Setup", "Business Intelligence" and "Power BI Config" cards' pages, the logs
 *  page, and the header's My Profile and Support Ticket. */
export const otherPages: ClassicPage[] = [
  { path: `${ADMIN_BASE}/faxworkforce`, title: "New Fax", crumbs: ADMIN_CRUMBS, newPath: "/app/intake", lazy: () => setup().then((m) => m.NewFaxPage) },
  {
    path: `${ADMIN_BASE}/labPortalConfiguration`,
    title: "Facility Portal",
    crumbs: ADMIN_CRUMBS,
    newPath: "/app/portal",
    lazy: () => setup().then((m) => m.FacilityPortalPage),
  },
  { path: `${ADMIN_BASE}/custom-data-migration`, title: "Data Migration", crumbs: ADMIN_CRUMBS, lazy: () => setup().then((m) => m.DataMigrationPage) },
  { path: `${ADMIN_BASE}/softwareVersion`, title: "Application Version", crumbs: ADMIN_CRUMBS, lazy: () => setup().then((m) => m.ApplicationVersionPage) },
  { path: `${ADMIN_BASE}/automation`, title: "Automation", crumbs: ADMIN_CRUMBS, newPath: "/app/messaging", lazy: () => setup().then((m) => m.AutomationPage) },
  { path: `${ADMIN_BASE}/aiConfig`, title: "AI Config", crumbs: ADMIN_CRUMBS, newPath: "/app/employees", lazy: () => setup().then((m) => m.AiConfigPage) },
  { path: `${ADMIN_BASE}/tenant`, title: "Tenant License Information", crumbs: ADMIN_CRUMBS, lazy: () => bi().then((m) => m.TenantLicensePage) },
  { path: `${ADMIN_BASE}/grouping`, title: "Report Group", crumbs: ADMIN_CRUMBS, lazy: () => bi().then((m) => m.ReportGroupPage) },
  { path: `${ADMIN_BASE}/smarten/users`, title: "User & Role", crumbs: ADMIN_CRUMBS, lazy: () => bi().then((m) => m.SmartenUsersPage) },
  {
    path: `${ADMIN_BASE}/smarten/grouppermission`,
    title: "Report Group Permission",
    crumbs: ADMIN_CRUMBS,
    lazy: () => bi().then((m) => m.GroupPermissionPage),
  },
  { path: `${ADMIN_BASE}/smarten/objectpermission`, title: "Object Permission", crumbs: ADMIN_CRUMBS, lazy: () => bi().then((m) => m.ObjectPermissionPage) },
  { path: `${ADMIN_BASE}/smarten/datapermission`, title: "Data Permission", crumbs: ADMIN_CRUMBS, lazy: () => bi().then((m) => m.DataPermissionPage) },
  { path: `${ADMIN_BASE}/powerBiReportConfig`, title: "Power BI Report", crumbs: ADMIN_CRUMBS, lazy: () => bi().then((m) => m.PowerBiReportPage) },
  { path: `${ADMIN_BASE}/powerBiGroupConfig`, title: "Power BI Report Group", crumbs: ADMIN_CRUMBS, lazy: () => bi().then((m) => m.PowerBiGroupPage) },
  { path: `${ADMIN_BASE}/powerBiGroupAssignUser`, title: "User & Role", crumbs: ADMIN_CRUMBS, lazy: () => bi().then((m) => m.PowerBiAssignUserPage) },
  {
    path: `${ADMIN_BASE}/adminLogsAudit`,
    title: "Logs & Audit",
    crumbs: ADMIN_CRUMBS,
    newPath: "/app/integrations",
    lazy: () => import("./LogsAuditPage").then((m) => m.LogsAuditPage),
  },
  {
    path: "/classic/profile",
    title: "My Profile",
    newPath: "/app/account/security",
    lazy: () => import("./ProfilePages").then((m) => m.MyProfilePage),
  },
  { path: "/classic/support", title: "Support Ticket", lazy: () => import("./ProfilePages").then((m) => m.SupportTicketPage) },
];

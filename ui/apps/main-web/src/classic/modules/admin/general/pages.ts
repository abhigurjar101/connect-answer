import type { ClassicPage } from "../../../registry/types";
import { ADMIN_BASE, ADMIN_CRUMBS } from "../shared";

/** The "General Setup" card's pages of the old Admin dashboard. */
export const generalPages: ClassicPage[] = [
  {
    path: `${ADMIN_BASE}/configurationTypeStatus`,
    title: "Type & Status",
    crumbs: ADMIN_CRUMBS,
    newPath: "/app/lists",
    lazy: () => import("./TypeStatusPage").then((m) => m.TypeStatusPage),
  },
  {
    path: `${ADMIN_BASE}/templateManagement`,
    title: "Outbound Template",
    crumbs: ADMIN_CRUMBS,
    newPath: "/app/messaging",
    lazy: () => import("./TemplatesPage").then((m) => m.TemplatesPage),
  },
  {
    path: `${ADMIN_BASE}/resource-working-hours`,
    title: "Calendar & Scheduler",
    crumbs: ADMIN_CRUMBS,
    newPath: "/app/scheduling",
    lazy: () => import("./CalendarSchedulerPage").then((m) => m.CalendarSchedulerPage),
  },
  {
    path: `${ADMIN_BASE}/campaigns`,
    title: "Campaign & Outreach",
    crumbs: ADMIN_CRUMBS,
    newPath: "/app/resupply",
    lazy: () => import("./CampaignsPage").then((m) => m.CampaignsPage),
  },
  {
    path: `${ADMIN_BASE}/complianceRule`,
    title: "Compliance Rule",
    crumbs: ADMIN_CRUMBS,
    newPath: "/app/rules",
    lazy: () => import("./CompliancePages").then((m) => m.ComplianceRulePage),
  },
  {
    path: `${ADMIN_BASE}/complianceFutureOrder`,
    title: "Compliance Future Order",
    crumbs: ADMIN_CRUMBS,
    newPath: "/app/compliance",
    lazy: () => import("./CompliancePages").then((m) => m.ComplianceFutureOrderPage),
  },
  {
    path: `${ADMIN_BASE}/complianceLongTermMonitoring`,
    title: "Long Term Monitoring",
    crumbs: ADMIN_CRUMBS,
    newPath: "/app/compliance",
    lazy: () => import("./CompliancePages").then((m) => m.LongTermMonitoringPage),
  },
];

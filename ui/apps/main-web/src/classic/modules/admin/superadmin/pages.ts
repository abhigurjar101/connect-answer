import type { ClassicPage } from "../../../registry/types";
import { ADMIN_BASE, ADMIN_CRUMBS } from "../shared";

/** The "Super Admin Function" card's pages of the old Admin dashboard. */
const ROLE_CRUMBS = [...ADMIN_CRUMBS, { label: "Role & Access", to: `${ADMIN_BASE}/role` }];
const ORCHESTRATION_CRUMBS = [...ADMIN_CRUMBS, { label: "Orchestration", to: `${ADMIN_BASE}/orchestration` }];

export const superadminPages: ClassicPage[] = [
  {
    path: `${ADMIN_BASE}/role`,
    title: "Role & Access",
    crumbs: ADMIN_CRUMBS,
    newPath: "/app/roles",
    lazy: () => import("./RolePages").then((m) => m.RoleListPage),
  },
  {
    path: `${ADMIN_BASE}/role/addRole`,
    title: "Add Role",
    crumbs: ROLE_CRUMBS,
    newPath: "/app/roles",
    lazy: () => import("./RolePages").then((m) => m.RoleAddPage),
  },
  {
    path: `${ADMIN_BASE}/role/:code`,
    title: "Edit Role",
    crumbs: ROLE_CRUMBS,
    newPath: "/app/roles/:code",
    lazy: () => import("./RolePages").then((m) => m.RoleEditPage),
  },
  {
    path: `${ADMIN_BASE}/work-flow-status`,
    title: "Workflow Status",
    crumbs: ADMIN_CRUMBS,
    lazy: () => import("./WorkflowStatusPage").then((m) => m.WorkflowStatusPage),
  },
  {
    path: `${ADMIN_BASE}/clearingHouseSetup`,
    title: "Clearing House Setup",
    crumbs: ADMIN_CRUMBS,
    newPath: "/app/integrations",
    lazy: () => import("./ClearingHousePage").then((m) => m.ClearingHousePage),
  },
  {
    path: `${ADMIN_BASE}/billingConfig`,
    title: "Edit Billing Module Setup",
    crumbs: ADMIN_CRUMBS,
    lazy: () => import("./BillingConfigPage").then((m) => m.BillingConfigPage),
  },
  {
    path: `${ADMIN_BASE}/adminAudit`,
    title: "CA Audit Setup",
    crumbs: ADMIN_CRUMBS,
    lazy: () => import("./SetupListPages").then((m) => m.AuditSetupPage),
  },
  {
    path: `${ADMIN_BASE}/feature`,
    title: "Tenant Feature",
    crumbs: ADMIN_CRUMBS,
    lazy: () => import("./SetupListPages").then((m) => m.FeaturePage),
  },
  {
    path: `${ADMIN_BASE}/tenantConfiguration`,
    title: "Tenant Setting",
    crumbs: ADMIN_CRUMBS,
    newPath: "/app/sign-in-settings",
    lazy: () => import("./TenantSettingPage").then((m) => m.TenantSettingPage),
  },
  {
    path: `${ADMIN_BASE}/connectEmailConf`,
    title: "Incoming Email",
    crumbs: ADMIN_CRUMBS,
    lazy: () => import("./SetupListPages").then((m) => m.IncomingEmailPage),
  },
  {
    path: `${ADMIN_BASE}/orchestration`,
    title: "Orchestration",
    crumbs: ADMIN_CRUMBS,
    lazy: () => import("./OrchestrationPages").then((m) => m.OrchestrationListPage),
  },
  {
    path: `${ADMIN_BASE}/orchestration/:instanceId`,
    title: "Orchestration",
    crumbs: ORCHESTRATION_CRUMBS,
    newPath: "/app/workflows/instances/:instanceId",
    lazy: () => import("./OrchestrationPages").then((m) => m.OrchestrationViewPage),
  },
  {
    path: `${ADMIN_BASE}/jobs`,
    title: "Job",
    crumbs: ADMIN_CRUMBS,
    lazy: () => import("./JobsPage").then((m) => m.JobsPage),
  },
  {
    path: `${ADMIN_BASE}/customDashboard`,
    title: "Custom Dashboard Config",
    crumbs: ADMIN_CRUMBS,
    newPath: "/app/reports",
    lazy: () => import("./CustomDashboardPage").then((m) => m.CustomDashboardPage),
  },
];

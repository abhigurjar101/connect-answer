import type { FeatureManifest } from "@connect/route-manifest";
import { Bell, Building2, CreditCard, History, LayoutGrid, Mail, ShieldCheck } from "lucide-react";
import type { ComponentType } from "react";

/** A lazy route that loads one named page component from its module. */
const page =
  <K extends string>(load: () => Promise<Record<K, ComponentType>>, name: K) =>
  () =>
    load().then((module) => ({ Component: module[name] }));

/** The staff portal areas, in side-list order. Paths keep the `/admin` prefix. */
export const adminRoutes: FeatureManifest = {
  feature: "admin",
  routes: [
    {
      index: true,
      lazy: page(() => import("./TenantsListPage"), "TenantsListPage"),
      nav: { key: "organizations", label: "Organizations", to: "/admin", icon: Building2, order: 1 },
    },
    {
      path: "/admin/tenants/:tenantId",
      lazy: page(() => import("./TenantDetailPage"), "TenantDetailPage"),
    },
    {
      path: "/admin/notifications",
      lazy: page(() => import("./NotificationsPage"), "NotificationsPage"),
      nav: { key: "notifications", label: "Notifications", icon: Bell, order: 2 },
    },
    {
      path: "/admin/modules",
      lazy: page(() => import("./ModuleAccessPage"), "ModuleAccessPage"),
      nav: { key: "modules", label: "Module access", icon: LayoutGrid, order: 3 },
    },
    {
      path: "/admin/billing",
      lazy: page(() => import("./BillingPage"), "BillingPage"),
      nav: { key: "billing", label: "Billing", icon: CreditCard, order: 4 },
    },
    {
      path: "/admin/invitations",
      lazy: page(() => import("./OrganizationInvitationsPage"), "OrganizationInvitationsPage"),
      nav: { key: "invitations", label: "Invitations", icon: Mail, order: 5 },
    },
    {
      path: "/admin/roles",
      lazy: page(() => import("./RolesPage"), "RolesPage"),
      nav: { key: "roles", label: "Roles and permissions", icon: ShieldCheck, order: 6 },
    },
    {
      path: "/admin/audit",
      lazy: page(() => import("./AuditPage"), "AuditPage"),
      nav: { key: "audit", label: "Audit log", icon: History, order: 7 },
    },
  ],
};

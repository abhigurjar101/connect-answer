import { UserCog } from "lucide-react";

import { defineClassicModule } from "../../registry/types";
import { billingPages } from "./billing/pages";
import { generalPages } from "./general/pages";
import { otherPages } from "./other/pages";
import { ADMIN_BASE } from "./shared";
import { superadminPages } from "./superadmin/pages";
import { tenantPages } from "./tenant/pages";

/**
 * The old Admin dashboard (`admin-module`): its setup cards (Super Admin Function, Tenant
 * Setup, Billing Setup, General Setup, Other Setup, Business Intelligence, Power BI Config)
 * and every setup page under them, plus the header's "My Profile" and "Support Ticket".
 * Builder: admin. Each card's pages are registered from its own folder's `pages.ts`.
 */
export default defineClassicModule({
  id: "admin",
  builder: "admin",
  nav: [{ id: "admin", title: "Admin", icon: UserCog, order: 16, to: ADMIN_BASE, manageOnly: true }],
  pages: [
    {
      path: ADMIN_BASE,
      title: "Admin Dashboard",
      newPath: "/app/setup",
      lazy: () => import("./AdminDashboardPage").then((m) => m.AdminDashboardPage),
    },
    ...superadminPages,
    ...tenantPages,
    ...billingPages,
    ...generalPages,
    ...otherPages,
  ],
});

import type { FeatureManifest } from "@connect/route-manifest";
import { CreditCard, House, SquareCheckBig } from "lucide-react";

/** Owner and admin only; the API checks the member's role again. */
export const MANAGE_WORKSPACE = "workspace.manage";

/** The workspace overview, organization setup and billing (under `/app`). */
export const workspaceRoutes: FeatureManifest = {
  feature: "workspace",
  routes: [
    {
      index: true,
      lazy: () => import("./WorkspaceHome").then((m) => ({ Component: m.WorkspaceHome })),
      nav: { key: "home", label: "Overview", to: "/app", icon: House, order: 1 },
    },
    {
      path: "/app/setup",
      lazy: () => import("./OnboardingPage").then((m) => ({ Component: m.OnboardingPage })),
      nav: {
        key: "setup",
        label: "Setup",
        icon: SquareCheckBig,
        order: 3,
        pages: [
          { to: "/app/setup", label: "Checklist" },
          { to: "/app/profile", label: "Organization profile" },
          { to: "/app/branches", label: "Branches" },
          { to: "/app/users", label: "Users" },
        ],
      },
    },
    {
      path: "/app/profile",
      lazy: () => import("./ProfilePage").then((m) => ({ Component: m.ProfilePage })),
    },
    {
      path: "/app/branches",
      lazy: () => import("./BranchesPage").then((m) => ({ Component: m.BranchesPage })),
    },
    {
      path: "/app/users",
      lazy: () => import("./UsersPage").then((m) => ({ Component: m.UsersPage })),
    },
    {
      path: "/app/users/:userId/permissions",
      lazy: () =>
        import("./MemberPermissionsPage").then((m) => ({ Component: m.MemberPermissionsPage })),
    },
    {
      path: "/app/billing",
      lazy: () => import("./BillingPage").then((m) => ({ Component: m.BillingPage })),
      nav: { key: "billing", label: "Billing", icon: CreditCard, order: 4, permission: MANAGE_WORKSPACE },
    },
  ],
};

import type { ClassicPage } from "../../../registry/types";
import { ADMIN_BASE, ADMIN_CRUMBS } from "../shared";

const under = (label: string, path: string) => [...ADMIN_CRUMBS, { label, to: `${ADMIN_BASE}/${path}` }];

/** The "Tenant Setup" card's pages of the old Admin dashboard. */
export const tenantPages: ClassicPage[] = [
  {
    path: `${ADMIN_BASE}/users`,
    title: "User & Permission",
    crumbs: ADMIN_CRUMBS,
    newPath: "/app/users",
    lazy: () => import("./UsersPage").then((m) => m.UsersPage),
  },
  {
    path: `${ADMIN_BASE}/users/addUser`,
    title: "Add User",
    crumbs: under("User & Permission", "users"),
    newPath: "/app/users",
    lazy: () => import("./UserAddPage").then((m) => m.UserAddPage),
  },
  {
    path: `${ADMIN_BASE}/users/:userId`,
    title: "Edit User",
    crumbs: under("User & Permission", "users"),
    newPath: "/app/users/:userId/permissions",
    lazy: () => import("./UserEditPage").then((m) => m.UserEditPage),
  },
  {
    path: `${ADMIN_BASE}/team-setup`,
    title: "Team Setup",
    crumbs: ADMIN_CRUMBS,
    newPath: "/app/teams",
    lazy: () => import("./TeamSetupPage").then((m) => m.TeamSetupPage),
  },
  {
    path: `${ADMIN_BASE}/branch-office`,
    title: "Branch Office",
    crumbs: ADMIN_CRUMBS,
    newPath: "/app/branches",
    lazy: () => import("./BranchOfficePage").then((m) => m.BranchOfficePage),
  },
  {
    path: `${ADMIN_BASE}/branch-office/:branchId`,
    title: "Branch Office",
    crumbs: under("Branch Office", "branch-office"),
    newPath: "/app/branches",
    lazy: () => import("./BranchOfficeEditPage").then((m) => m.BranchOfficeEditPage),
  },
  {
    path: `${ADMIN_BASE}/company`,
    title: "Company",
    crumbs: ADMIN_CRUMBS,
    newPath: "/app/profile",
    lazy: () => import("./CompanyPage").then((m) => m.CompanyPage),
  },
  {
    path: `${ADMIN_BASE}/warehouse`,
    title: "Warehouse",
    crumbs: ADMIN_CRUMBS,
    newPath: "/app/inventory",
    lazy: () => import("./WarehousePage").then((m) => m.WarehousePage),
  },
  {
    path: `${ADMIN_BASE}/ordertypes`,
    title: "Order Type",
    crumbs: ADMIN_CRUMBS,
    lazy: () => import("./OrderTypesPage").then((m) => m.OrderTypesPage),
  },
  {
    path: `${ADMIN_BASE}/doctor`,
    title: "Doctor / Provider",
    crumbs: ADMIN_CRUMBS,
    newPath: "/app/directory",
    lazy: () => import("./DoctorPage").then((m) => m.DoctorPage),
  },
  {
    path: `${ADMIN_BASE}/doctor/:personId`,
    title: "Doctor / Provider",
    crumbs: under("Doctor / Provider", "doctor"),
    newPath: "/app/directory",
    lazy: () => import("./DoctorEditPage").then((m) => m.DoctorEditPage),
  },
  {
    path: `${ADMIN_BASE}/facility`,
    title: "Facility Group",
    crumbs: ADMIN_CRUMBS,
    newPath: "/app/directory",
    lazy: () => import("./FacilityPage").then((m) => m.FacilityPage),
  },
  {
    path: `${ADMIN_BASE}/facility/:placeId`,
    title: "Facility",
    crumbs: under("Facility Group", "facility"),
    newPath: "/app/directory",
    lazy: () => import("./FacilityEditPage").then((m) => m.FacilityEditPage),
  },
  {
    path: `${ADMIN_BASE}/holidaySetup`,
    title: "Holiday",
    crumbs: ADMIN_CRUMBS,
    newPath: "/app/scheduling",
    lazy: () => import("./HolidayPage").then((m) => m.HolidayPage),
  },
];

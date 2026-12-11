import type { FeatureManifest } from "@connect/route-manifest";
import { Users } from "lucide-react";

/** The AI employee directory. Sam's own page lists under this area. */
export const employeesRoutes: FeatureManifest = {
  feature: "employees",
  routes: [
    {
      path: "/app/employees",
      lazy: () => import("./EmployeesPage").then((m) => ({ Component: m.EmployeesPage })),
      nav: {
        key: "employees",
        label: "AI employees",
        icon: Users,
        order: 2,
        pages: [
          { to: "/app/employees", label: "Directory" },
          { to: "/app/sam", label: "Sam" },
          { to: "/app/sam/how-it-works", label: "How Sam works" },
        ],
      },
    },
  ],
};

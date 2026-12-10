import { House, User } from "lucide-react";

import { CLASSIC_HOME } from "../../registry/registry";
import { defineClassicModule } from "../../registry/types";

/**
 * The classic home: the old "Dashboard" group and its "User" dashboard. Owned by the shell
 * (classicshell). Other modules add items to the "dashboards" group with `parent`.
 */
export default defineClassicModule({
  id: "home",
  builder: "classicshell",
  nav: [
    { id: "dashboards", title: "Dashboard", icon: House, order: 1, group: true },
    { id: "user", title: "User", icon: User, order: 1, parent: "dashboards", to: CLASSIC_HOME },
  ],
  pages: [
    {
      path: CLASSIC_HOME,
      title: "Dashboard",
      newPath: "/app",
      lazy: () => import("../../shell/HomePage").then((m) => m.HomePage),
    },
  ],
});

import { Calendar, ClipboardCheck, RefreshCw } from "lucide-react";

import { defineClassicModule } from "../../registry/types";
import { CALENDAR, calendarPages } from "./calendar/pages";
import { COMPLIANCE, compliancePages } from "./compliance/pages";
import { RESUPPLY, resupplyPages } from "./resupply/pages";

/**
 * The old Compliance dashboard (`compliance-module`), Calendar and Resupply.
 * Builder: compliance-resupply-calendar. New API features: compliance, scheduling,
 * resupply. Each area registers its pages in its own `pages.ts`.
 */
export default defineClassicModule({
  id: "compliance-resupply-calendar",
  builder: "compliance-resupply-calendar",
  nav: [
    {
      id: "complianceDashboard",
      title: "Compliance",
      icon: ClipboardCheck,
      order: 2,
      to: COMPLIANCE,
      permission: "compliance.see",
    },
    {
      id: "calendar_routing",
      title: "Calendar",
      icon: Calendar,
      order: 9,
      to: `${CALENDAR}/appointment`,
      permission: "scheduling.see",
    },
    { id: "resupply", title: "Resupply", icon: RefreshCw, order: 11, to: RESUPPLY, permission: "resupply.see" },
  ],
  pages: [...compliancePages, ...calendarPages, ...resupplyPages],
});

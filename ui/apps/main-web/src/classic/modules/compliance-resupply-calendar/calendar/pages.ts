import type { ClassicPage } from "../../../registry/types";

export const CALENDAR = "/classic/calendar";

/**
 * The old Calendar page and its tabs: Appointment (the scheduler), Route Planning and Map,
 * plus one appointment's page. Every tab page shows the same tab strip, as the old page did.
 */
export const calendarPages: ClassicPage[] = [
  {
    path: `${CALENDAR}/appointment`,
    title: "Calendar",
    newPath: "/app/scheduling",
    lazy: () => import("./AppointmentTab").then((m) => m.AppointmentTab),
  },
  {
    path: `${CALENDAR}/routingTab`,
    title: "Calendar",
    newPath: "/app/scheduling",
    lazy: () => import("./RoutingTab").then((m) => m.RoutingTab),
  },
  {
    path: `${CALENDAR}/mapTab`,
    title: "Calendar",
    newPath: "/app/scheduling",
    lazy: () => import("./MapTab").then((m) => m.MapTab),
  },
  {
    path: `${CALENDAR}/appointment/:appointmentId`,
    title: "Appointment",
    newPath: "/app/scheduling/appointments/:appointmentId",
    lazy: () => import("./AppointmentDetailPage").then((m) => m.AppointmentDetailPage),
  },
];

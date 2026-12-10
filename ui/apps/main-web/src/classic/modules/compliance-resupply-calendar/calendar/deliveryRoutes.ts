import type { Route, Stop } from "../../../../features/scheduling/routesApi";

/** A route stop that is a delivery appointment (not a stock transfer leg). */
export type DeliveryStop = Stop & { appointment: NonNullable<Stop["appointment"]> };

/** A route as the old Calendar screens show it: delivery stops only. */
export type DeliveryRoute = Omit<Route, "stops"> & { stops: DeliveryStop[] };

const isDelivery = (stop: Stop): stop is DeliveryStop => stop.appointment !== null;

/**
 * The old Calendar had no transfer legs on a technician's route, so its screens list the
 * delivery stops only. Transfers stay visible on the new-look route plan.
 */
export const deliveryRoutes = (routes: Route[]): DeliveryRoute[] => routes.map((route) => ({ ...route, stops: route.stops.filter(isDelivery) }));

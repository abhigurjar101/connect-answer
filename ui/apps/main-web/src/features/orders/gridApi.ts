import { guarded } from "../../lib/access";
import { apiCall } from "../../lib/api";

/**
 * The order grid's extra columns for a page of orders (`POST /orders/grid-facts`): the
 * insurance each order bills first and second, its referral source and its newest note.
 */

export interface GridFacts {
  order_id: string;
  primary_insurance: string;
  secondary_insurance: string;
  referral_source: string;
  last_comment: string;
  last_comment_at: string | null;
}

/** The most orders one call describes. */
export const GRID_PAGE = 200;

const base = (tenantId: string) => `/tenants/${tenantId}/orders`;

/** Asks page by page; an empty list asks nothing. */
export async function fetchGridFacts(tenantId: string, orderIds: string[]): Promise<Map<string, GridFacts>> {
  const found = new Map<string, GridFacts>();
  const ids = [...new Set(orderIds)];
  for (let start = 0; start < ids.length; start += GRID_PAGE) {
    const page = ids.slice(start, start + GRID_PAGE);
    const answer = await guarded("orders.see", "the order grid's columns", () =>
      apiCall<{ facts: GridFacts[] }>(`${base(tenantId)}/grid-facts`, { method: "POST", body: { order_ids: page } }),
    );
    for (const facts of answer.facts) found.set(facts.order_id, facts);
  }
  return found;
}

/** Changes some of an order's working details (an empty value removes one). */
export const saveOrderDetailValues = (tenantId: string, orderId: string, values: Record<string, string>) =>
  guarded("orders.change", "changing orders", () =>
    apiCall<unknown>(`${base(tenantId)}/${orderId}/details`, { method: "PUT", body: { values, items: {} } }),
  );

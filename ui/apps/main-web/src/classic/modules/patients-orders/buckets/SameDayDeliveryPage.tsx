import { useMemo } from "react";

import type { Order } from "../../../../features/orders/api";
import { useClassicHeader } from "../../../components";
import { todayIso } from "../shared/format";
import { OrderBucketGrid } from "./orderGrid";

/** The old "STAT" bucket (same day delivery orders): open orders needed today or earlier.
 *  The API has no needed-date filter, so the open orders are narrowed here. */
const SEARCH = { status: "open" };

export function SameDayDeliveryPage() {
  const today = todayIso();
  const keep = useMemo(() => (order: Order) => order.needed_date !== "" && order.needed_date <= today, [today]);
  const header = useMemo(() => ({ title: "STAT" }), []);
  useClassicHeader(header);
  return <OrderBucketGrid label="STAT" queryKey="open" search={SEARCH} keep={keep} storageKey="classic.po.stat" />;
}

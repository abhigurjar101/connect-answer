import { OrderBucketGrid } from "./orderGrid";

/** The old "Unassigned Orders" bucket: open orders nobody is assigned to, in the bucket
 *  grid, with Bulk Action to assign them. */
const SEARCH = { status: "open", unassigned: true };

export function UnassignedOrdersPage() {
  return <OrderBucketGrid label="Unassigned Orders" queryKey="unassigned" search={SEARCH} storageKey="classic.po.unassigned" />;
}

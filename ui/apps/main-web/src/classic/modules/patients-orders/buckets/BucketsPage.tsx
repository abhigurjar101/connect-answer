import { useMemo } from "react";
import { useSearchParams } from "react-router";

import { APPROVAL_LABEL, type OrderSearch } from "../../../../features/orders/api";
import { useClassicHeader } from "../../../components";
import { OrderBucketGrid } from "./orderGrid";
import { PatientDashboard } from "./PatientDashboard";
import { SepStreamGrid, SyncHistoryGrid } from "./StreamGrids";

/**
 * A workflow bucket (Dashboard > a bucket card): the bucket grid, or the same orders in
 * the patient dashboard view. The home page opens it with `?status=` (open, on_hold,
 * done, cancelled) or `?approval=pending`; `?view=patient` opens the patient dashboard.
 * The old "Sync History" and "SEP Stream" buckets open with `?view=syncHistory` and
 * `?view=sepStream`: the integration log, and the paperwork sent to doctors to sign.
 */

const STATUS_TITLE: Record<string, string> = {
  open: "Open Orders",
  on_hold: "On Hold Orders",
  done: "Completed Orders",
  cancelled: "Cancelled Orders",
};

export function BucketsPage() {
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "";
  const approval = params.get("approval") ?? "";
  const view = params.get("view") ?? "";
  const search: OrderSearch = useMemo(() => ({ ...(status ? { status } : {}), ...(approval ? { approval } : {}) }), [status, approval]);
  const title =
    view === "syncHistory"
      ? "Sync History"
      : view === "sepStream"
        ? "SEP Stream"
        : approval
          ? approval === "pending"
            ? "Pending Approval"
            : (APPROVAL_LABEL[approval] ?? "Orders")
          : (STATUS_TITLE[status] ?? "All Orders");
  const key = `${status}|${approval}`;

  const header = useMemo(() => {
    const go = (next: string) => {
      const copy = new URLSearchParams(params);
      if (next) copy.set("view", next);
      else copy.delete("view");
      setParams(copy);
    };
    const orderViews = view === "" || view === "patient";
    return {
      title,
      actions: orderViews ? (
        <>
          <button type="button" className={view === "" ? "cc-btn" : "cc-btn cc-btn-stroked"} aria-pressed={view === ""} onClick={() => go("")}>
            Grid View
          </button>
          <button type="button" className={view === "patient" ? "cc-btn" : "cc-btn cc-btn-stroked"} aria-pressed={view === "patient"} onClick={() => go("patient")}>
            Patient Dashboard
          </button>
        </>
      ) : undefined,
    };
  }, [title, view, params, setParams]);
  useClassicHeader(header);

  if (view === "syncHistory") return <SyncHistoryGrid />;
  if (view === "sepStream") return <SepStreamGrid />;
  if (view === "patient") return <PatientDashboard label={title} search={search} queryKey={key} />;
  return <OrderBucketGrid label={title} queryKey={key} search={search} storageKey={`classic.po.bucket.${key}`} />;
}

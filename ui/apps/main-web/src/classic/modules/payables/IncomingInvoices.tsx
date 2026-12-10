import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Navigate, useNavigate, useSearchParams } from "react-router";

import { BILL_STATUS, fetchBills, type Bill } from "../../../features/payables/api";
import { LoadState, StatusChip, useClassicAccess } from "../../components";
import { ApLayout } from "./ApLayout";
import { BillView } from "./BillView";
import { AP, bucketOf, money, usDate, useTenantId, useVendors, type InvoiceBucket } from "./shared";

/**
 * The old incoming invoice buckets: Inbox, In Review, Approval and Rejected / Deleted.
 * The invoices are cards on the left with a search box; the chosen one shows on the
 * right with its commands. "Add Bill" opens the bill form.
 *
 * Inbox: bills entered and not yet reconciled. In Review: bills whose reconcile found
 * differences. Approval: bills that match, waiting for approval. Rejected / Deleted: bills
 * voided.
 */

export const BUCKET_TITLE: Record<InvoiceBucket, string> = {
  inbox: "Inbox",
  inreview: "Review",
  approval: "Approval",
  rejected: "Rejected / Deleted",
};

const STATUSES: Record<InvoiceBucket, string[]> = {
  inbox: ["entered"],
  inreview: ["entered"],
  approval: ["matched"],
  rejected: ["void"],
};

function InvoiceCard({ bill, chosen, onChoose, vendorName }: { bill: Bill; chosen: boolean; onChoose: () => void; vendorName: string }) {
  return (
    <button type="button" className="ap-card" aria-pressed={chosen} onClick={onChoose}>
      <span className="ap-card-row">
        <strong>{bill.invoice_number}</strong>
        <span>{money(bill.total, bill.currency)}</span>
      </span>
      <span className="ap-card-row">
        <small>{vendorName}</small>
        <small>{usDate(bill.created_at)}</small>
      </span>
      <span className="ap-card-row">
        <StatusChip status={bill.status} label={BILL_STATUS[bill.status] ?? bill.status} />
        {bill.issues.length ? <small className="ap-issue">{bill.issues.length} difference(s)</small> : null}
      </span>
    </button>
  );
}

export function IncomingInvoices({ bucket }: { bucket: InvoiceBucket }) {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const access = useClassicAccess();
  const vendors = useVendors();
  const [params, setParams] = useSearchParams();
  const [words, setWords] = useState("");
  const bills = useQuery({
    queryKey: ["classic", "ap", "bills", tenantId, bucket],
    retry: false,
    queryFn: () => fetchBills(tenantId, { limit: 200, sort: "-created_at" }, STATUSES[bucket]),
  });
  const rows = (bills.data?.rows ?? [])
    .filter((bill) => bucketOf(bill) === bucket)
    .filter((bill) => !words || `${bill.invoice_number} ${vendors.name(bill.vendor_id)}`.toLowerCase().includes(words.toLowerCase()));
  const chosenId = params.get("bill") ?? rows[0]?.id ?? "";
  const canAdd = access.canWrite("payables.change");

  return (
    <ApLayout
      actions={
        canAdd ? (
          <button type="button" className="cc-btn cc-btn-accent" onClick={() => void navigate(`${AP}/apInvoice`)}>
            Add Bill
          </button>
        ) : undefined
      }
    >
      <div className="ap-split">
        <section className="ap-list" aria-label={BUCKET_TITLE[bucket]}>
          <h2>{BUCKET_TITLE[bucket]}</h2>
          <input type="search" placeholder="Search" aria-label="Search" value={words} onChange={(event) => setWords(event.target.value)} />
          <LoadState loading={bills.isPending} error={bills.error} onRetry={() => void bills.refetch()}>
            {rows.length === 0 ? <p className="cc-loading">No data found.</p> : null}
            {rows.map((bill) => (
              <InvoiceCard key={bill.id} bill={bill} vendorName={vendors.name(bill.vendor_id)} chosen={bill.id === chosenId} onChoose={() => setParams({ bill: bill.id }, { replace: true })} />
            ))}
          </LoadState>
        </section>
        <section className="ap-detail" aria-label="Invoice">
          {chosenId ? <BillView key={chosenId} billId={chosenId} onChanged={() => void bills.refetch()} /> : <p className="cc-loading">No data found.</p>}
        </section>
      </div>
    </ApLayout>
  );
}

export const ApInbox = () => <IncomingInvoices bucket="inbox" />;
export const ApInreview = () => <IncomingInvoices bucket="inreview" />;
export const ApApproval = () => <IncomingInvoices bucket="approval" />;
export const ApRejected = () => <IncomingInvoices bucket="rejected" />;

/** The AP dashboard opens on its first bucket, as the old one did. */
export const ApHome = () => <Navigate to={`${AP}/apInbox`} replace />;

import { useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  Ban,
  ChevronDown,
  ChevronRight,
  ClipboardCheck,
  FileStack,
  FileText,
  Gavel,
  HandCoins,
  Landmark,
  Maximize2,
  Minimize2,
  Printer,
  Receipt,
  ScrollText,
  Search,
  Send,
  Users,
  Wallet,
} from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { useNavigate } from "react-router";

import {
  fetchBatches as fetchClaimBatches,
  fetchCharges,
  fetchDeposits,
  fetchInvoices,
  fetchPayments,
  fetchRemittances,
} from "../../../features/billing/api";
import { fetchBatches as fetchWriteOffBatches, fetchBuckets, fetchCandidates, fetchWorkList, type WorkRow } from "../../../features/billing/workApi";
import { Card, DataGrid, LoadState, useClassicAccess, useClassicHeader } from "../../components";
import { useWorkLookups, workColumns } from "./columns";
import { BASE, BucketTile, BulkActionDialog, useChosen, useMyId, useTenantId } from "./shared";

/**
 * The old Billing Dashboard: the bucket cards (the "Billing" card shows Ready for Billing,
 * Validation Errors and Ready for Claim side by side), then "My Tasks" with the claims
 * assigned to the person and their AR notes, each a grid with "Bulk Action".
 */

/** Where each old bucket opens (the old `BILLING_BUCKET_ID` routes). */
export const BUCKET_PATH = {
  readyForBilling: `${BASE}/readyConfirmation?tab=readyForBilling`,
  validationErrors: `${BASE}/readyConfirmation?tab=validationErrors`,
  readyForClaim: `${BASE}/readyConfirmation?tab=readyForInvoice`,
  claimErrors: `${BASE}/parentChildWorkFlow/SUBMISSION_ERRORS`,
  batchClaim: `${BASE}/batchClaim`,
  readyForPrint: `${BASE}/parentChildWorkFlow/READY_FOR_PRINTING`,
  submitted: `${BASE}/parentChildWorkFlow/SUBMITTED`,
  deposits: `${BASE}/deposit`,
  paymentReceipt: `${BASE}/paymentReceipt`,
  denials: `${BASE}/parentChildWorkFlow/DENIALS`,
  patientStatement: `${BASE}/gridDetails/PATIENT_STATEMENT`,
  ar: `${BASE}/gridDetails/AR_STATEMENT`,
  erl: `${BASE}/erl`,
  writeOff: `${BASE}/writeoff`,
  patientCollection: `${BASE}/gridDetails/PATIENT_COLLECTION`,
  lop: `${BASE}/parentChildWorkFlow/LOP`,
};

/** A count, or null when the person may not see that list (the card is then hidden). */
function useCount<T = number>(key: string, count: (tenantId: string) => Promise<T>) {
  const tenantId = useTenantId();
  return useQuery({
    queryKey: ["classic", "billing", "count", tenantId, key],
    staleTime: 60_000,
    retry: false,
    queryFn: async () => {
      try {
        return await count(tenantId);
      } catch {
        return null;
      }
    },
  }).data;
}

function Tile(props: { name: string; count: number | null | undefined; to: string; icon: ReactNode }) {
  if (props.count === null) return null;
  return <BucketTile {...props} />;
}

function Buckets() {
  const buckets = useCount<Record<string, number>>("buckets", (tenantId) =>
    fetchBuckets(tenantId).then((rows) => rows.reduce<Record<string, number>>((all, row) => ({ ...all, [row.bucket]: row.count }), {})),
  );
  const bucket = (key: string) => (buckets === undefined ? undefined : buckets === null ? null : (buckets[key] ?? 0));
  const readyForBilling = useCount("charges-open", (tenantId) => fetchCharges(tenantId, { status: "open", limit: 1 }).then((found) => found.total));
  const batches = useCount("batches", (tenantId) => fetchClaimBatches(tenantId, { limit: 1 }).then((found) => found.total));
  const deposits = useCount("deposits", (tenantId) => fetchDeposits(tenantId, { limit: 1 }).then((found) => found.total));
  const receipts = useCount("payments", (tenantId) => fetchPayments(tenantId, { limit: 1 }).then((found) => found.total));
  const statements = useCount("invoices", (tenantId) => fetchInvoices(tenantId, { limit: 1 }).then((found) => found.total));
  const ar = useCount("work", (tenantId) => fetchWorkList(tenantId, { limit: 1 }).then((found) => found.total));
  const erl = useCount("erl", (tenantId) => fetchRemittances(tenantId, { status: "received", limit: 1 }).then((found) => found.total));
  const writeOffs = useCount("write-offs", (tenantId) => fetchWriteOffBatches(tenantId, { status: "proposed", limit: 1 }).then((found) => found.total));
  const lop = useCount("lop", (tenantId) => fetchWorkList(tenantId, { lop: true, limit: 1 }).then((found) => found.total));
  const collection = useCount("collection", (tenantId) => fetchCandidates(tenantId).then((found) => found.candidates.filter((row) => !row.claim_id).length));

  const billingChildren = [
    { name: "Ready for Billing", count: readyForBilling, to: BUCKET_PATH.readyForBilling },
    { name: "Validation Errors", count: bucket("draft"), to: BUCKET_PATH.validationErrors },
    { name: "Ready for Claim", count: bucket("ready"), to: BUCKET_PATH.readyForClaim },
  ].filter((child) => child.count !== null);

  return (
    <div className="cb-tiles" aria-label="Billing buckets">
      {billingChildren.length ? <BucketTile name="Billing" icon={<ClipboardCheck size={20} />}>{billingChildren}</BucketTile> : null}
      <Tile name="Claim Errors" count={bucket("rejected")} to={BUCKET_PATH.claimErrors} icon={<AlertTriangle size={20} />} />
      <Tile name="Batch Claim" count={batches} to={BUCKET_PATH.batchClaim} icon={<FileStack size={20} />} />
      <Tile name="Ready For Print Claims" count={bucket("ready")} to={BUCKET_PATH.readyForPrint} icon={<Printer size={20} />} />
      <Tile name="Submitted" count={bucket("waiting")} to={BUCKET_PATH.submitted} icon={<Send size={20} />} />
      <Tile name="Deposits" count={deposits} to={BUCKET_PATH.deposits} icon={<Landmark size={20} />} />
      <Tile name="Payment Receipt" count={receipts} to={BUCKET_PATH.paymentReceipt} icon={<Receipt size={20} />} />
      <Tile name="Denials" count={bucket("denied")} to={BUCKET_PATH.denials} icon={<Ban size={20} />} />
      <Tile name="Patient Statement" count={statements} to={BUCKET_PATH.patientStatement} icon={<FileText size={20} />} />
      <Tile name="AR" count={ar} to={BUCKET_PATH.ar} icon={<Wallet size={20} />} />
      <Tile name="ERL" count={erl} to={BUCKET_PATH.erl} icon={<ScrollText size={20} />} />
      <Tile name="Write Off" count={writeOffs} to={BUCKET_PATH.writeOff} icon={<HandCoins size={20} />} />
      <Tile name="Patient Collection" count={collection} to={BUCKET_PATH.patientCollection} icon={<Users size={20} />} />
      <Tile name="LOP" count={lop} to={BUCKET_PATH.lop} icon={<Gavel size={20} />} />
    </div>
  );
}

/** One expandable group of My Tasks with its grid and the Bulk Action button. */
function TaskGroup({ title, rows, onChanged }: { title: string; rows: WorkRow[]; onChanged: () => void }) {
  const [open, setOpen] = useState(false);
  const chosen = useChosen();
  const [bulk, setBulk] = useState(false);
  const look = useWorkLookups(open ? rows : []);
  const access = useClassicAccess();
  if (!rows.length) return null;
  return (
    <div className="cb-group">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? <ChevronDown size={16} aria-hidden /> : <ChevronRight size={16} aria-hidden />}
        <span>{title}</span>
        <span>({rows.length.toLocaleString()})</span>
      </button>
      {open ? (
        <div className="cb-group-body">
          <DataGrid
            label={`${title} tasks`}
            columns={workColumns(look, chosen)}
            rows={rows}
            rowKey={(row) => row.claim_id}
            defaultPageSize={10}
            storageKey={`billing-my-task-${title}`}
          />
          {access.canWrite("billing.claims.change") && chosen.ids.length > 0 ? (
            <div className="cb-footer">
              <button type="button" className="cc-btn cc-btn-accent" onClick={() => setBulk(true)}>
                Bulk Action
              </button>
            </div>
          ) : null}
          {bulk ? (
            <BulkActionDialog
              claimIds={chosen.ids}
              onClose={() => setBulk(false)}
              onDone={() => {
                setBulk(false);
                chosen.clear();
                onChanged();
              }}
            />
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function MyTasks() {
  const tenantId = useTenantId();
  const me = useMyId();
  const [big, setBig] = useState(false);
  const tasks = useQuery({
    queryKey: ["classic", "billing", "my-tasks", tenantId, me],
    enabled: Boolean(me),
    retry: false,
    queryFn: () => fetchWorkList(tenantId, { assigned_to: me, limit: 200 }),
  });
  const rows = tasks.data?.rows ?? [];
  const notes = rows.filter((row) => row.follow_up_on);
  return (
    <div style={big ? { position: "fixed", inset: 8, zIndex: 20, overflow: "auto" } : undefined}>
      <Card
        title="My Tasks"
        actions={
          <button type="button" className="cc-icon-button" aria-label={big ? "Minimize" : "Maximize"} title={big ? "Minimize" : "Maximize"} onClick={() => setBig(!big)}>
            {big ? <Minimize2 size={16} aria-hidden /> : <Maximize2 size={16} aria-hidden />}
          </button>
        }
      >
        <LoadState loading={tasks.isPending && Boolean(me)} error={tasks.error} onRetry={() => void tasks.refetch()}>
          {rows.length === 0 ? <p className="cc-loading">No tasks assigned to you.</p> : null}
          <TaskGroup title="Claim" rows={rows} onChanged={() => void tasks.refetch()} />
          <TaskGroup title="AR Notes" rows={notes} onChanged={() => void tasks.refetch()} />
        </LoadState>
      </Card>
    </div>
  );
}

/** The title bar's "Search Patient Claim" box: opens Billing Search with the words. */
export function ClaimSearchBox() {
  const navigate = useNavigate();
  const [text, setText] = useState("");
  return (
    <form
      role="search"
      className="cb-toolbar"
      style={{ margin: 0 }}
      onSubmit={(event) => {
        event.preventDefault();
        void navigate(`${BASE}/billing-search${text.trim() ? `?q=${encodeURIComponent(text.trim())}` : ""}`);
      }}
    >
      <input aria-label="Search Patient Claim" placeholder="Search Patient Claim" value={text} onChange={(event) => setText(event.target.value)} />
      <button type="submit" className="cc-icon-button" aria-label="Search" title="Search">
        <Search size={16} aria-hidden />
      </button>
    </form>
  );
}

export function BillingDashboard() {
  const access = useClassicAccess();
  const header = useMemo(() => ({ actions: <ClaimSearchBox /> }), []);
  useClassicHeader(header);
  return (
    <div>
      <Buckets />
      {access.can("billing.see") ? <MyTasks /> : null}
    </div>
  );
}

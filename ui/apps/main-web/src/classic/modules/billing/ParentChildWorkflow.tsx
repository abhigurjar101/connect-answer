import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router";

import { fetchClaims } from "../../../features/billing/api";
import { fetchWorkList, printClaim } from "../../../features/billing/workApi";
import { messageOf } from "../../../lib/api";
import { DataGrid, useClassicAccess, useClassicHeader, useClassicToast } from "../../components";
import { claimColumns, useClaimLookups, useWorkLookups, workColumns } from "./columns";
import { BASE, BulkActionDialog, useChosen, useTenantId } from "./shared";

/**
 * The old claim workflow buckets (`parentChildWorkFlow/:bucketTypeCd`): Claim Errors,
 * Ready For Print Claims, Printed Claim, Submitted, Denials, Correction Claim, Voided and
 * LOP. Buckets the work list knows (and LOP, the claims flagged letter of protection on
 * the claim page) show what each claim still owes and take "Bulk Action"; the others
 * list claims by status.
 */

interface BucketDef {
  title: string;
  /** The work list's bucket. */
  bucket?: string;
  /** Or claims by status. */
  status?: string;
  /** Narrows the claims further. */
  keep?: (claim: { submitted_how: string | null }) => boolean;
  printable?: boolean;
  /** Only the claims flagged letter of protection. */
  lop?: boolean;
}

export const WORKFLOW_BUCKETS: Record<string, BucketDef> = {
  SUBMISSION_ERRORS: { title: "Claim Errors", bucket: "rejected" },
  READY_FOR_PRINTING: { title: "Ready For Print Claims", status: "ready", printable: true },
  PRINTED_CLAIM: { title: "Printed Claim", status: "submitted", keep: (claim) => claim.submitted_how === "paper" },
  SUBMITTED: { title: "Submitted", bucket: "waiting" },
  DENIALS: { title: "Denials", bucket: "denied" },
  CORRECTION_CLAIM: { title: "Correction Claim", status: "corrected" },
  VOID_CLAIM: { title: "Voided", status: "void" },
  LOP: { title: "LOP", lop: true },
};

function WorkBucket({ def }: { def: BucketDef }) {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const access = useClassicAccess();
  const chosen = useChosen();
  const [bulk, setBulk] = useState(false);
  const work = useQuery({
    queryKey: ["classic", "billing", "work-bucket", tenantId, def.bucket, def.lop],
    retry: false,
    queryFn: () => fetchWorkList(tenantId, { bucket: def.bucket, lop: def.lop, limit: 200 }),
  });
  const rows = work.data?.rows ?? [];
  const look = useWorkLookups(rows);
  return (
    <div>
      <DataGrid
        label={def.title}
        columns={workColumns(look, chosen)}
        rows={rows}
        loading={work.isPending}
        error={work.error ? messageOf(work.error) : undefined}
        rowKey={(row) => row.claim_id}
        onRowClick={(row) => void navigate(`${BASE}/claims/${row.claim_id}`)}
        storageKey={`billing-${def.bucket ?? (def.lop ? "lop" : "")}`}
        exportName={def.title}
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
            void work.refetch();
          }}
        />
      ) : null}
    </div>
  );
}

function StatusBucket({ def }: { def: BucketDef }) {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const chosen = useChosen();
  const [busy, setBusy] = useState(false);
  const claims = useQuery({ queryKey: ["classic", "billing", "claims", tenantId, def.status], retry: false, queryFn: () => fetchClaims(tenantId, { status: def.status, limit: 200 }) });
  const rows = (claims.data?.rows ?? []).filter((row) => !def.keep || def.keep(row));
  const look = useClaimLookups(rows);

  const print = async () => {
    setBusy(true);
    let printed = 0;
    const problems: string[] = [];
    for (const id of chosen.ids) {
      try {
        await printClaim(tenantId, id, { data_only: false });
        printed += 1;
      } catch (caught) {
        problems.push(`${rows.find((row) => row.id === id)?.number ?? ""}: ${messageOf(caught)}`);
      }
    }
    setBusy(false);
    chosen.clear();
    void claims.refetch();
    if (printed) toast.success(`${printed} claim(s) printed. The forms are in each claim's documents.`);
    if (problems.length) toast.error(problems.join(" "));
  };

  return (
    <div>
      <DataGrid
        label={def.title}
        columns={claimColumns(look, def.printable ? chosen : undefined)}
        rows={rows}
        loading={claims.isPending}
        error={claims.error ? messageOf(claims.error) : undefined}
        rowKey={(row) => row.id}
        onRowClick={(row) => void navigate(`${BASE}/claims/${row.id}`)}
        storageKey={`billing-${def.status}`}
        exportName={def.title}
      />
      {def.printable && access.canWrite("billing.claims.change") ? (
        <div className="cb-footer">
          <button type="button" className="cc-btn cc-btn-accent" disabled={busy || !chosen.ids.length} onClick={() => void print()}>
            Print
          </button>
        </div>
      ) : null}
    </div>
  );
}

export function ParentChildWorkflow() {
  const { bucketTypeCd = "" } = useParams();
  const def = WORKFLOW_BUCKETS[bucketTypeCd];
  const header = useMemo(() => ({ title: def?.title ?? "Billing Bucket" }), [def]);
  useClassicHeader(header);
  if (!def) return <p>This bucket is not known.</p>;
  return def.bucket || def.lop ? <WorkBucket def={def} /> : <StatusBucket def={def} />;
}

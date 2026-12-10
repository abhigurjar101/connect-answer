import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import {
  adjustmentText,
  fetchClaim,
  fetchClaims,
  fetchRemittance,
  LINE_STATUS,
  matchLine,
  postRemittance,
  REMITTANCE_SOURCE,
  REMITTANCE_STATUS,
  type RemittanceDetail,
  type RemittanceLine,
} from "../../../features/billing/api";
import { messageOf } from "../../../lib/api";
import { DataGrid, Dialog, LoadState, SelectField, StatusChip, useClassicAccess, useClassicToast, type GridColumn } from "../../components";
import { ClaimLink, ErrorLine, money, usePayers, usDate, useTenantId } from "./shared";

/**
 * One payer payment (a remittance): the old "Payment Apply" view of a payment receipt and
 * the old "View ERL Details" popup. The summary, the lines by claim, matching a line the
 * module could not match, and posting ("Autopost").
 */

export function remittanceTotals(found: RemittanceDetail) {
  const applied = found.lines.filter((line) => line.status === "posted").reduce((sum, line) => sum + line.paid_cents, 0);
  const claims = new Set(found.lines.map((line) => line.claim_number)).size;
  return { applied, unapplied: found.remittance.total_cents - applied, claims };
}

function MatchDialog({ line, payerId, remittanceId, onClose, onDone }: { line: RemittanceLine; payerId: string; remittanceId: string; onClose: () => void; onDone: () => void }) {
  const tenantId = useTenantId();
  const [claimId, setClaimId] = useState("");
  const [claimLineId, setClaimLineId] = useState("");
  const [error, setError] = useState("");
  const claims = useQuery({ queryKey: ["classic", "billing", "payer-claims", tenantId, payerId], retry: false, queryFn: () => fetchClaims(tenantId, { payer_id: payerId, limit: 200 }) });
  const lines = useQuery({ queryKey: ["classic", "billing", "claim", tenantId, claimId], enabled: Boolean(claimId), retry: false, queryFn: () => fetchClaim(tenantId, claimId) });
  const save = async () => {
    try {
      await matchLine(tenantId, remittanceId, line.id, claimLineId);
      onDone();
    } catch (caught) {
      setError(messageOf(caught));
    }
  };
  return (
    <Dialog
      title="Match Line"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-accent" disabled={!claimLineId} onClick={() => void save()}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <p>
        Line {line.number}: claim {line.claim_number}, {line.code} on {usDate(line.service_from)}, paid {money(line.paid_cents)}.
      </p>
      <SelectField
        label="Claim"
        placeholder="Select"
        options={(claims.data?.rows ?? []).map((claim) => ({ value: claim.id, label: `${claim.number} (${money(claim.total_cents, claim.currency)})` }))}
        value={claimId}
        onChange={(event) => {
          setClaimId(event.target.value);
          setClaimLineId("");
        }}
      />
      <SelectField
        label="Claim Line"
        placeholder="Select"
        disabled={!claimId}
        options={(lines.data?.lines ?? []).map((item) => ({ value: item.id, label: `${item.number}. ${item.code} ${usDate(item.service_from)} ${money(item.amount_cents)}` }))}
        value={claimLineId}
        onChange={(event) => setClaimLineId(event.target.value)}
      />
      <ErrorLine text={error} />
    </Dialog>
  );
}

export function RemittanceView({ remittanceId, title = "Payment Receipt" }: { remittanceId: string; title?: string }) {
  const tenantId = useTenantId();
  const payers = usePayers();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const [matching, setMatching] = useState<RemittanceLine | null>(null);
  const [busy, setBusy] = useState(false);
  const found = useQuery({ queryKey: ["classic", "billing", "remittance", tenantId, remittanceId], retry: false, queryFn: () => fetchRemittance(tenantId, remittanceId) });
  const canPost = access.canWrite("billing.payments.post");

  const post = async () => {
    setBusy(true);
    try {
      await postRemittance(tenantId, remittanceId);
      toast.success("Payment posted successfully.");
      void found.refetch();
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  const columns: GridColumn<RemittanceLine>[] = [
    { id: "claim_number", header: "Claim No", cell: (line) => <ClaimLink id={line.claim_id} number={line.claim_number} /> },
    { id: "service_from", header: "Service Date", value: (line) => usDate(line.service_from) },
    { id: "code", header: "CPT", value: (line) => [line.code, ...line.modifiers].join(" ") },
    { id: "billed", header: "Charge($)", align: "right", value: (line) => line.billed_cents, cell: (line) => money(line.billed_cents) },
    { id: "paid", header: "Payment($)", align: "right", value: (line) => line.paid_cents, cell: (line) => money(line.paid_cents) },
    {
      id: "adjusted",
      header: "Adjustment($)",
      align: "right",
      value: (line) => line.adjustments.reduce((sum, row) => sum + row.amount_cents, 0),
      cell: (line) => money(line.adjustments.reduce((sum, row) => sum + row.amount_cents, 0)),
    },
    { id: "message", header: "Remarks" },
    { id: "adjustments", header: "Adjustment Details (Group, Amount, Reason)", value: (line) => adjustmentText(line.adjustments, (cents) => money(cents)) },
    { id: "status", header: "Status", value: (line) => LINE_STATUS[line.status] ?? line.status, cell: (line) => <StatusChip status={line.status} label={LINE_STATUS[line.status] ?? line.status} /> },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (line) =>
        line.status === "unmatched" && canPost ? (
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setMatching(line)}>
            Match
          </button>
        ) : null,
    },
  ];

  return (
    <LoadState loading={found.isPending} error={found.error} onRetry={() => void found.refetch()}>
      {found.data ? (
        <>
          <h3 className="cb-section">{title}</h3>
          <dl className="cb-summary">
            <div><dt>Payment Receipt ID / No.:</dt><dd>{found.data.remittance.reference}</dd></div>
            <div><dt>Deposit ID:</dt><dd>{found.data.remittance.deposit_id ? "In a deposit" : "None"}</dd></div>
            <div><dt>Transfer Type:</dt><dd>Payment</dd></div>
            <div><dt>From:</dt><dd>Insurance</dd></div>
            <div><dt>Insurance</dt><dd>{payers.name(found.data.remittance.payer_id)}</dd></div>
            <div><dt>Method:</dt><dd>{REMITTANCE_SOURCE[found.data.remittance.source] ?? found.data.remittance.source}</dd></div>
            <div><dt>Check/Ref. No.:</dt><dd>{found.data.remittance.trace_number}</dd></div>
            <div><dt>Check Date:</dt><dd>{usDate(found.data.remittance.paid_on)}</dd></div>
            <div><dt>Payment($):</dt><dd>{money(found.data.remittance.total_cents, found.data.remittance.currency)}</dd></div>
            <div><dt>Applied($):</dt><dd>{money(remittanceTotals(found.data).applied)}</dd></div>
            <div><dt>Unapplied($):</dt><dd>{money(remittanceTotals(found.data).unapplied)}</dd></div>
            <div><dt>No. of Claim:</dt><dd>{remittanceTotals(found.data).claims}</dd></div>
            <div><dt>Status:</dt><dd>{REMITTANCE_STATUS[found.data.remittance.status] ?? found.data.remittance.status}</dd></div>
          </dl>
          {found.data.difference_cents ? (
            <div className="cc-alert" data-tone="warning">
              The lines and the payment differ by {money(found.data.difference_cents)}.
            </div>
          ) : null}
          <DataGrid label="Payment lines" columns={columns} rows={found.data.lines} rowKey={(line) => line.id} defaultPageSize={25} />
          {found.data.provider_adjustments.length ? (
            <>
              <h3 className="cb-section">Provider Adjustments</h3>
              <table className="cb-lines">
                <thead>
                  <tr>
                    <th>Code</th>
                    <th>Reference</th>
                    <th className="cb-num">Amount($)</th>
                    <th>Note</th>
                  </tr>
                </thead>
                <tbody>
                  {found.data.provider_adjustments.map((row) => (
                    <tr key={row.id}>
                      <td>{row.label || row.code}</td>
                      <td>{row.reference}</td>
                      <td className="cb-num">{money(row.amount_cents)}</td>
                      <td>{row.note}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          ) : null}
          {canPost && found.data.remittance.status !== "posted" ? (
            <div className="cb-footer">
              <button type="button" className="cc-btn cc-btn-accent" disabled={busy} onClick={() => void post()}>
                Autopost
              </button>
            </div>
          ) : null}
          {matching ? (
            <MatchDialog
              line={matching}
              payerId={found.data.remittance.payer_id}
              remittanceId={remittanceId}
              onClose={() => setMatching(null)}
              onDone={() => {
                setMatching(null);
                toast.success("Line matched.");
                void found.refetch();
              }}
            />
          ) : null}
        </>
      ) : null}
    </LoadState>
  );
}

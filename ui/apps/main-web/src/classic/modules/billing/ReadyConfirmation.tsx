import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";

import { fetchCharges, fetchClaims, makeClaims, readyClaim, submitClaim, type Charge, type Claim } from "../../../features/billing/api";
import { messageOf } from "../../../lib/api";
import { DataGrid, Tabs, useClassicAccess, useClassicToast, useConfirm, type GridColumn } from "../../components";
import { claimColumns, useClaimLookups } from "./columns";
import {
  BASE,
  choiceColumn,
  daysSince,
  money,
  OrderLink,
  PatientLink,
  useBranches,
  useChosen,
  useContacts,
  useOrders,
  usePayers,
  usePeople,
  usePolicies,
  usDate,
  useTenantId,
} from "./shared";

/**
 * The old Ready Confirmation page ("Ready For Billing"): three tabs.
 * - Ready for Billing: orders with charges not yet on a claim. "Submit to Bill" makes their
 *   claims; "Create Batch Claim" makes them, makes them ready and sends them together.
 * - Validation Errors: draft claims, with the number of errors the scrub found.
 * - Ready for Claim: claims ready to send.
 */

interface OrderToBill {
  order_id: string;
  contact_id: string;
  first_charge_at: string;
  amount_cents: number;
  currency: string;
  charges: Charge[];
}

function byOrder(charges: Charge[]): OrderToBill[] {
  const map = new Map<string, OrderToBill>();
  for (const charge of charges) {
    const found = map.get(charge.order_id) ?? { order_id: charge.order_id, contact_id: charge.contact_id, first_charge_at: charge.created_at, amount_cents: 0, currency: charge.currency, charges: [] };
    found.amount_cents += charge.amount_cents;
    found.charges.push(charge);
    if (charge.created_at < found.first_charge_at) found.first_charge_at = charge.created_at;
    map.set(charge.order_id, found);
  }
  return [...map.values()];
}

function ReadyForBilling() {
  const tenantId = useTenantId();
  const toast = useClassicToast();
  const confirm = useConfirm();
  const access = useClassicAccess();
  const chosen = useChosen();
  const [busy, setBusy] = useState(false);
  const charges = useQuery({
    queryKey: ["classic", "billing", "open-charges", tenantId],
    retry: false,
    queryFn: () => fetchCharges(tenantId, { status: "open", limit: 200 }),
  });
  const rows = byOrder((charges.data?.rows ?? []).filter((charge) => charge.party !== "patient"));
  const contacts = useContacts(rows.map((row) => row.contact_id));
  const orders = useOrders(rows.map((row) => row.order_id));
  const branches = useBranches();
  const people = usePeople();
  const payers = usePayers();
  const policies = usePolicies(rows.map((row) => row.contact_id));
  /** The insurance billed first: the patient's primary policy in force. */
  const insurance = (row: OrderToBill) => {
    const policy = policies.primary(row.contact_id);
    return policy ? policy.payer_name || payers.name(policy.payer_id) : "";
  };

  const columns: GridColumn<OrderToBill>[] = [
    choiceColumn<OrderToBill>(chosen, (row) => row.order_id, (row) => `order ${orders.get(row.order_id)?.number ?? ""}`),
    { id: "patient", header: "Patient Name", value: (row) => contacts.name(row.contact_id), cell: (row) => <PatientLink id={row.contact_id} contacts={contacts} /> },
    { id: "dob", header: "Patient DOB", width: 110, value: (row) => contacts.dob(row.contact_id) },
    { id: "order", header: "Order#", width: 100, value: (row) => orders.get(row.order_id)?.number ?? "", cell: (row) => <OrderLink id={row.order_id} orders={orders} /> },
    { id: "branch", header: "Order Branch", value: (row) => branches.name(orders.get(row.order_id)?.branch_id) },
    { id: "insurance", header: "Insurance", value: insurance },
    { id: "policy", header: "Policy No", value: (row) => policies.primary(row.contact_id)?.member_id ?? "" },
    { id: "type", header: "Order Type", value: (row) => orders.get(row.order_id)?.order_type ?? "" },
    { id: "days", header: "Days Outstanding", align: "right", width: 120, value: (row) => daysSince(row.first_charge_at) },
    { id: "amount", header: "Charge($)", align: "right", width: 110, value: (row) => row.amount_cents, cell: (row) => money(row.amount_cents, row.currency) },
    { id: "setup", header: "Setup Date", hidden: true, value: (row) => usDate(orders.get(row.order_id)?.created_at) },
    { id: "assign", header: "Assign To", hidden: true, value: (row) => people.name(orders.get(row.order_id)?.assignee_id) },
    { id: "patient_branch", header: "Patient Branch", hidden: true, value: (row) => branches.name(contacts.get(row.contact_id)?.branch_id) },
    { id: "workflow", header: "Workflow Status", hidden: true, value: (row) => orders.get(row.order_id)?.status ?? "" },
  ];

  const submit = async (batch: boolean) => {
    const ids = chosen.ids;
    if (!ids.length) return;
    if (batch && !(await confirm({ title: "Create Batch Claim", message: `Make claims for ${ids.length} order(s), make them ready and send them together through the clearinghouse?` }))) return;
    setBusy(true);
    let made = 0;
    let sent = 0;
    const problems: string[] = [];
    for (const orderId of ids) {
      try {
        const claims = await makeClaims(tenantId, orderId);
        made += claims.length;
        if (batch) {
          for (const claim of claims) {
            try {
              await readyClaim(tenantId, claim.id);
              await submitClaim(tenantId, claim.id, "electronic");
              sent += 1;
            } catch (caught) {
              problems.push(`Claim ${claim.number}: ${messageOf(caught)}`);
            }
          }
        }
      } catch (caught) {
        problems.push(`Order ${orders.get(orderId)?.number ?? ""}: ${messageOf(caught)}`);
      }
    }
    setBusy(false);
    chosen.clear();
    void charges.refetch();
    if (made) toast.success(batch ? `${made} claim(s) made, ${sent} sent in a batch.` : `${made} claim(s) made.`);
    if (problems.length) toast.error(problems.join(" "));
  };

  const canAct = access.canWrite("billing.claims.change");
  return (
    <div>
      <DataGrid
        label="Ready for Billing"
        columns={columns}
        rows={rows}
        loading={charges.isPending}
        error={charges.error ? messageOf(charges.error) : undefined}
        rowKey={(row) => row.order_id}
        storageKey="billing-ready-for-billing"
        exportName="ready-for-billing"
      />
      {canAct ? (
        <div className="cb-footer">
          <button type="button" className="cc-btn cc-btn-accent" disabled={busy || !chosen.ids.length} onClick={() => void submit(false)}>
            Submit to Bill
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" disabled={busy || !chosen.ids.length || !access.canWrite("billing.claims.submit")} onClick={() => void submit(true)}>
            Create Batch Claim
          </button>
        </div>
      ) : null}
    </div>
  );
}

function ClaimTab({ status, label, sendable }: { status: string; label: string; sendable?: boolean }) {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const chosen = useChosen();
  const [busy, setBusy] = useState(false);
  const claims = useQuery({
    queryKey: ["classic", "billing", "claims", tenantId, status],
    retry: false,
    queryFn: () => fetchClaims(tenantId, { status, limit: 200 }),
  });
  const rows = claims.data?.rows ?? [];
  const columns = claimColumns(useClaimLookups(rows), sendable ? chosen : undefined);

  const send = async () => {
    setBusy(true);
    let sent = 0;
    const problems: string[] = [];
    for (const id of chosen.ids) {
      try {
        await submitClaim(tenantId, id, "electronic");
        sent += 1;
      } catch (caught) {
        problems.push(`${rows.find((row: Claim) => row.id === id)?.number ?? ""}: ${messageOf(caught)}`);
      }
    }
    setBusy(false);
    chosen.clear();
    void claims.refetch();
    if (sent) toast.success(`${sent} claim(s) sent.`);
    if (problems.length) toast.error(problems.join(" "));
  };

  return (
    <div>
      <DataGrid
        label={label}
        columns={columns}
        rows={rows}
        loading={claims.isPending}
        error={claims.error ? messageOf(claims.error) : undefined}
        rowKey={(row) => row.id}
        onRowClick={(row) => void navigate(`${BASE}/claims/${row.id}`)}
        storageKey={`billing-${status}`}
        exportName={label}
      />
      {sendable && access.canWrite("billing.claims.submit") ? (
        <div className="cb-footer">
          <button type="button" className="cc-btn cc-btn-accent" disabled={busy || !chosen.ids.length} onClick={() => void send()}>
            Submit Claim
          </button>
        </div>
      ) : null}
    </div>
  );
}

const TABS = ["readyForBilling", "validationErrors", "readyForInvoice"];

export function ReadyConfirmation() {
  const [params, setParams] = useSearchParams();
  const tab = TABS.includes(params.get("tab") ?? "") ? (params.get("tab") as string) : "readyForBilling";
  const items = useMemo(
    () => [
      { id: "readyForBilling", label: "Ready for Billing", content: <ReadyForBilling /> },
      { id: "validationErrors", label: "Validation Errors", content: <ClaimTab status="draft" label="Validation Errors" /> },
      { id: "readyForInvoice", label: "Ready for Claim", content: <ClaimTab status="ready" label="Ready for Claim" sendable /> },
    ],
    [],
  );
  return <Tabs label="Ready Confirmation" items={items} value={tab} onChange={(id) => setParams({ tab: id }, { replace: true })} />;
}

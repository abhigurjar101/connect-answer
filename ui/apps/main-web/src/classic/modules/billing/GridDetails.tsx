import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { CLAIM_STATUS, fetchInvoices, type Invoice } from "../../../features/billing/api";
import { fetchCandidates, fetchStatementPrints, fetchWorkList, printStatement, type Candidate, type StatementPrint, type WorkRow } from "../../../features/billing/workApi";
import { messageOf } from "../../../lib/api";
import { DataGrid, StatusChip, useClassicAccess, useClassicHeader, useClassicToast, type GridColumn } from "../../components";
import {
  BASE,
  choiceColumn,
  ClaimLink,
  daysSince,
  money,
  OrderLink,
  PatientLink,
  useAccounts,
  useBranches,
  useChosen,
  useContacts,
  useOrders,
  usePeople,
  usDate,
  useTenantId,
  type Contacts,
} from "./shared";

/**
 * The old billing bucket grids (`gridDetails/:bucketTypeCd`): Patient Statement (patients
 * with open statements, "Print Statement"), AR (claims with a balance, by patient) and
 * Patient Collection (balances the patients owe themselves).
 */

export const GRID_TITLE: Record<string, string> = {
  PATIENT_STATEMENT: "Patient Statement",
  AR_STATEMENT: "AR",
  PATIENT_COLLECTION: "Patient Collection",
};

type Branches = { name: (id: string | null | undefined) => string };

/** The patient columns every bucket starts with (the branch is the patient's). */
function patientColumns<T>(contacts: Contacts, branches: Branches, contactOf: (row: T) => string): GridColumn<T>[] {
  return [
    { id: "patient", header: "Patient Name", value: (row) => contacts.name(contactOf(row)), cell: (row) => <PatientLink id={contactOf(row)} contacts={contacts} /> },
    { id: "dob", header: "Patient DOB", width: 110, value: (row) => contacts.dob(contactOf(row)) },
    { id: "branch", header: "Branch Name", value: (row) => branches.name(contacts.get(contactOf(row))?.branch_id) },
    { id: "address", header: "Patient Address", value: (row) => contacts.address(contactOf(row)) },
  ];
}

function phoneColumns<T>(contacts: Contacts, contactOf: (row: T) => string): GridColumn<T>[] {
  return [
    { id: "phone", header: "Phone#", hidden: true, value: (row) => contacts.get(contactOf(row))?.phone ?? "" },
    { id: "mobile", header: "Cell Phone#", hidden: true, value: (row) => contacts.get(contactOf(row))?.mobile ?? "" },
    { id: "work", header: "Work Phone#", hidden: true, value: (row) => contacts.get(contactOf(row))?.work_phone ?? "" },
  ];
}

interface StatementRow {
  contact_id: string;
  invoices: Invoice[];
  due_cents: number;
  charge_cents: number;
  currency: string;
  prints: StatementPrint[];
}

function PatientStatementBucket() {
  const tenantId = useTenantId();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const people = usePeople();
  const chosen = useChosen();
  const [busy, setBusy] = useState(false);
  const data = useQuery({
    queryKey: ["classic", "billing", "statement-bucket", tenantId],
    retry: false,
    queryFn: async () => {
      const [invoices, prints] = await Promise.all([fetchInvoices(tenantId, { limit: 200 }), fetchStatementPrints(tenantId, { limit: 200 }).catch(() => ({ rows: [] as StatementPrint[], total: 0 }))]);
      const map = new Map<string, StatementRow>();
      for (const invoice of invoices.rows) {
        const row = map.get(invoice.contact_id) ?? { contact_id: invoice.contact_id, invoices: [], due_cents: 0, charge_cents: 0, currency: invoice.currency, prints: [] };
        row.invoices.push(invoice);
        row.charge_cents += invoice.total_cents;
        if (invoice.status === "open") row.due_cents += invoice.total_cents;
        map.set(invoice.contact_id, row);
      }
      for (const print of prints.rows) map.get(print.contact_id)?.prints.push(print);
      return [...map.values()].filter((row) => row.due_cents > 0);
    },
  });
  const rows = data.data ?? [];
  const contacts = useContacts(rows.map((row) => row.contact_id));
  const branches = useBranches();
  const accounts = useAccounts(rows.map((row) => row.contact_id));
  const account = (row: StatementRow) => accounts.get(row.contact_id);
  const latestOpen = (row: StatementRow) => row.invoices.filter((invoice) => invoice.status === "open").sort((a, b) => b.issued_on.localeCompare(a.issued_on))[0];
  const lastPrint = (row: StatementRow) => [...row.prints].sort((a, b) => b.printed_at.localeCompare(a.printed_at))[0];

  const print = async (rowsToPrint: StatementRow[]) => {
    setBusy(true);
    let printed = 0;
    const problems: string[] = [];
    for (const row of rowsToPrint) {
      const invoice = latestOpen(row);
      if (!invoice) continue;
      try {
        await printStatement(tenantId, invoice.id);
        printed += 1;
      } catch (caught) {
        problems.push(`${contacts.name(row.contact_id)}: ${messageOf(caught)}`);
      }
    }
    setBusy(false);
    chosen.clear();
    void data.refetch();
    if (printed) toast.success(`${printed} statement(s) printed.`);
    if (problems.length) toast.error(problems.join(" "));
  };

  const columns: GridColumn<StatementRow>[] = [
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) => {
        const invoice = latestOpen(row);
        return invoice ? (
          <Link to={`/classic/billing/forms?form=statement&invoice=${invoice.id}`} onClick={(event) => event.stopPropagation()}>
            View
          </Link>
        ) : null;
      },
    },
    choiceColumn<StatementRow>(chosen, (row) => row.contact_id, (row) => contacts.name(row.contact_id) || "patient"),
    ...patientColumns<StatementRow>(contacts, branches, (row) => row.contact_id),
    { id: "charge", header: "Charge($)", align: "right", value: (row) => row.charge_cents, cell: (row) => money(row.charge_cents, row.currency) },
    { id: "paid", header: "Patient Paid($)", align: "right", value: (row) => account(row)?.paid_cents ?? null, cell: (row) => money(account(row)?.paid_cents, row.currency) },
    { id: "unapplied", header: "Patient Unapplied($)", align: "right", value: (row) => account(row)?.on_account_cents ?? null, cell: (row) => money(account(row)?.on_account_cents, row.currency) },
    { id: "adjusted", header: "Patient Adjustment($)", align: "right", value: (row) => account(row)?.adjusted_cents ?? null, cell: (row) => money(account(row)?.adjusted_cents, row.currency) },
    { id: "refund", header: "Patient Refund($)", align: "right", value: (row) => account(row)?.refunded_cents ?? null, cell: (row) => money(account(row)?.refunded_cents, row.currency) },
    { id: "due", header: "Patient Due($)", align: "right", value: (row) => row.due_cents, cell: (row) => money(row.due_cents, row.currency) },
    { id: "count", header: "Patient Statement Count", align: "right", value: (row) => row.prints.length },
    { id: "printed_by", header: "Last Printed By", value: (row) => people.name(lastPrint(row)?.printed_by) },
    { id: "printed_at", header: "Last Statement Created Date", value: (row) => usDate(lastPrint(row)?.printed_at) },
    ...phoneColumns<StatementRow>(contacts, (row) => row.contact_id),
  ];
  return (
    <div>
      <DataGrid
        label="Patient Statement"
        columns={columns}
        rows={rows}
        loading={data.isPending}
        error={data.error ? messageOf(data.error) : undefined}
        rowKey={(row) => row.contact_id}
        storageKey="billing-patient-statement"
        exportName="patient-statement"
      />
      {access.canWrite("billing.payments.post") ? (
        <div className="cb-footer">
          <button type="button" className="cc-btn cc-btn-accent" disabled={busy || !chosen.ids.length} onClick={() => void print(rows.filter((row) => chosen.has(row.contact_id)))}>
            Print Statement
          </button>
        </div>
      ) : null}
    </div>
  );
}

function ArBucket() {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const work = useQuery({ queryKey: ["classic", "billing", "ar", tenantId], retry: false, queryFn: () => fetchWorkList(tenantId, { limit: 200 }) });
  const rows = (work.data?.rows ?? []).filter((row) => row.balance_cents > 0);
  const contacts = useContacts(rows.map((row) => row.contact_id));
  const branches = useBranches();
  const orders = useOrders(rows.map((row) => row.order_id));
  const columns: GridColumn<WorkRow>[] = [
    ...patientColumns<WorkRow>(contacts, branches, (row) => row.contact_id),
    { id: "number", header: "Claim No", cell: (row) => <ClaimLink id={row.claim_id} number={row.number} /> },
    { id: "status", header: "Claim Status", value: (row) => CLAIM_STATUS[row.status] ?? row.status, cell: (row) => <StatusChip status={row.status} label={CLAIM_STATUS[row.status] ?? row.status} /> },
    { id: "order", header: "Order #", value: (row) => orders.get(row.order_id)?.number ?? "", cell: (row) => <OrderLink id={row.order_id} orders={orders} /> },
    { id: "follow_up_on", header: "Date Needed", hidden: true, value: (row) => usDate(row.follow_up_on) },
    { id: "total", header: "Charge($)", align: "right", value: (row) => row.total_cents, cell: (row) => money(row.total_cents, row.currency) },
    { id: "balance", header: "Patient Due($)", align: "right", value: (row) => row.balance_cents, cell: (row) => money(row.balance_cents, row.currency) },
    ...phoneColumns<WorkRow>(contacts, (row) => row.contact_id),
    { id: "days", header: "Days Outstanding", align: "right", value: (row) => daysSince(row.status_changed_at) },
  ];
  return (
    <DataGrid
      label="AR"
      columns={columns}
      rows={rows}
      loading={work.isPending}
      error={work.error ? messageOf(work.error) : undefined}
      rowKey={(row) => row.claim_id}
      onRowClick={(row) => void navigate(`${BASE}/claims/${row.claim_id}`)}
      storageKey="billing-ar"
      exportName="ar"
    />
  );
}

function CollectionBucket() {
  const tenantId = useTenantId();
  const found = useQuery({ queryKey: ["classic", "billing", "collection", tenantId], retry: false, queryFn: () => fetchCandidates(tenantId) });
  const rows = (found.data?.candidates ?? []).filter((row) => !row.claim_id);
  const contacts = useContacts(rows.map((row) => row.contact_id));
  const branches = useBranches();
  const columns: GridColumn<Candidate>[] = [
    ...patientColumns<Candidate>(contacts, branches, (row) => row.contact_id),
    { id: "code", header: "HCPCS" },
    { id: "owed", header: "Patient Due($)", align: "right", value: (row) => row.owed_cents, cell: (row) => money(row.owed_cents) },
    { id: "age_days", header: "Days Outstanding", align: "right" },
    ...phoneColumns<Candidate>(contacts, (row) => row.contact_id),
  ];
  return (
    <DataGrid
      label="Patient Collection"
      columns={columns}
      rows={rows}
      loading={found.isPending}
      error={found.error ? messageOf(found.error) : undefined}
      rowKey={(row) => row.charge_id ?? row.contact_id}
      storageKey="billing-patient-collection"
      exportName="patient-collection"
    />
  );
}

export function GridDetails() {
  const { bucketTypeCd = "" } = useParams();
  const header = useMemo(() => ({ title: GRID_TITLE[bucketTypeCd] ?? "Billing Bucket" }), [bucketTypeCd]);
  useClassicHeader(header);
  if (bucketTypeCd === "PATIENT_STATEMENT") return <PatientStatementBucket />;
  if (bucketTypeCd === "AR_STATEMENT") return <ArBucket />;
  if (bucketTypeCd === "PATIENT_COLLECTION") return <CollectionBucket />;
  return <p>This bucket is not known.</p>;
}

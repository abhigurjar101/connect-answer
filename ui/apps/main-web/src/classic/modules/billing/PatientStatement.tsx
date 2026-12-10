import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";

import { fetchInvoice, INVOICE_STATUS, type Invoice } from "../../../features/billing/api";
import { fetchStatementPrints, type StatementPrint } from "../../../features/billing/workApi";
import { messageOf } from "../../../lib/api";
import { DataGrid, useGridQuery, type GridColumn } from "../../components";
import { money, PatientLink, useAccounts, useBranches, useContacts, usePeople, usDate, useTenantId } from "./shared";

/**
 * The old "Patient Statement" page (`viewPatientStatement`): every statement printed, with
 * its amounts, who printed it and when, and "View" to see it again.
 */

interface Row {
  print: StatementPrint;
  invoice: Invoice | null;
}

export function PatientStatementPage() {
  const tenantId = useTenantId();
  const { query, onQueryChange } = useGridQuery();
  const people = usePeople();
  const prints = useQuery({
    queryKey: ["classic", "billing", "statement-prints", tenantId, query.offset, query.limit],
    retry: false,
    queryFn: async () => {
      const found = await fetchStatementPrints(tenantId, { offset: query.offset, limit: query.limit });
      const ids = [...new Set(found.rows.map((row) => row.invoice_id))];
      const invoices = new Map((await Promise.all(ids.map((id) => fetchInvoice(tenantId, id).catch(() => null)))).filter((item): item is Invoice => item !== null).map((item) => [item.id, item]));
      return { rows: found.rows.map((print): Row => ({ print, invoice: invoices.get(print.invoice_id) ?? null })), total: found.total };
    },
  });
  const rows = prints.data?.rows ?? [];
  const contacts = useContacts(rows.map((row) => row.print.contact_id));
  const accounts = useAccounts(rows.map((row) => row.print.contact_id));
  const branches = useBranches();
  const account = (row: Row) => accounts.get(row.print.contact_id);
  const columns: GridColumn<Row>[] = [
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) => <Link to={`/classic/billing/forms?form=statement&invoice=${row.print.invoice_id}`}>View</Link>,
    },
    { id: "number", header: "Statement No", value: (row) => row.invoice?.number ?? "" },
    { id: "patient", header: "Patient Name", value: (row) => contacts.name(row.print.contact_id), cell: (row) => <PatientLink id={row.print.contact_id} contacts={contacts} /> },
    { id: "dob", header: "Patient DOB", value: (row) => contacts.dob(row.print.contact_id) },
    { id: "branch", header: "Branch Name", value: (row) => branches.name(contacts.get(row.print.contact_id)?.branch_id) },
    { id: "address", header: "Patient Address", value: (row) => contacts.address(row.print.contact_id) },
    { id: "mode", header: "Statement Mode", value: (row) => (row.print.run_id ? "Statement run" : "Printed") },
    { id: "charge", header: "Charge($)", align: "right", value: (row) => row.invoice?.total_cents ?? null, cell: (row) => money(row.invoice?.total_cents, row.invoice?.currency) },
    { id: "paid", header: "Patient Paid($)", align: "right", value: (row) => account(row)?.paid_cents ?? null, cell: (row) => money(account(row)?.paid_cents, account(row)?.currency) },
    { id: "unapplied", header: "Patient Unapplied($)", align: "right", value: (row) => account(row)?.on_account_cents ?? null, cell: (row) => money(account(row)?.on_account_cents, account(row)?.currency) },
    { id: "adjusted", header: "Patient Adjustment($)", align: "right", value: (row) => account(row)?.adjusted_cents ?? null, cell: (row) => money(account(row)?.adjusted_cents, account(row)?.currency) },
    {
      id: "due",
      header: "Patient Due($)",
      align: "right",
      value: (row) => (row.invoice?.status === "open" ? row.invoice.total_cents : 0),
      cell: (row) => (row.invoice ? `${money(row.invoice.status === "open" ? row.invoice.total_cents : 0, row.invoice.currency)} (${INVOICE_STATUS[row.invoice.status] ?? row.invoice.status})` : ""),
    },
    { id: "printed_by", header: "Printed By", value: (row) => people.name(row.print.printed_by) },
    { id: "printed_at", header: "Statement Date", value: (row) => usDate(row.print.printed_at) },
  ];
  return (
    <DataGrid
      label="Patient Statement"
      columns={columns}
      rows={rows}
      total={prints.data?.total}
      query={query}
      onQueryChange={onQueryChange}
      loading={prints.isPending}
      error={prints.error ? messageOf(prints.error) : undefined}
      rowKey={(row) => row.print.id}
      storageKey="billing-view-patient-statement"
      exportName="patient-statements"
    />
  );
}

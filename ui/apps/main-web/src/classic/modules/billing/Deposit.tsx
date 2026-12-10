import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router";

import {
  addDeposit,
  changeDeposit,
  closeDeposit,
  DEPOSIT_STATUS,
  fetchDeposit,
  fetchDeposits,
  fetchRemittances,
  putInDeposit,
  REMITTANCE_SOURCE,
  REMITTANCE_STATUS,
  type Deposit,
  type DepositDetail,
  type Remittance,
} from "../../../features/billing/api";
import { messageOf } from "../../../lib/api";
import {
  Checkbox,
  DataGrid,
  DateField,
  Dialog,
  FormGrid,
  LoadState,
  SelectField,
  StatusChip,
  Tabs,
  TextArea,
  TextField,
  useClassicAccess,
  useClassicHeader,
  useClassicToast,
  useConfirm,
  type GridColumn,
} from "../../components";
import { BASE, choiceColumn, ErrorLine, money, OrderLink, useBranches, useChosen, useOrders, usePayers, usePeople, usDate, useTenantId, type Orders } from "./shared";

/**
 * The old Deposits pages: Open Deposits and Closed Deposits, and the deposit form ("Add
 * Deposit" / "Edit Deposit") with the receipts put in it.
 */

const DEPOSIT_PATH = `${BASE}/deposit`;

function DepositList({ status }: { status: "open" | "closed" }) {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const branches = useBranches();
  const people = usePeople();
  const deposits = useQuery({
    queryKey: ["classic", "billing", "deposits", tenantId],
    retry: false,
    queryFn: async () => {
      const found = await fetchDeposits(tenantId, { limit: 200 });
      const details = await Promise.all(found.rows.map((row) => fetchDeposit(tenantId, row.id).catch(() => null)));
      return found.rows.map((row, index) => ({ row, detail: details[index] ?? null }));
    },
  });
  const rows = (deposits.data ?? []).filter((item) => item.row.status === status);
  type Row = { row: Deposit; detail: DepositDetail | null };
  const columns: GridColumn<Row>[] = [
    { id: "number", header: "Deposit ID", value: (item) => item.row.number },
    { id: "status", header: "Status", value: (item) => DEPOSIT_STATUS[item.row.status] ?? item.row.status, cell: (item) => <StatusChip status={item.row.status} label={DEPOSIT_STATUS[item.row.status] ?? item.row.status} /> },
    { id: "paid", header: "Paid($)", align: "right", value: (item) => item.detail?.total_cents ?? null, cell: (item) => money(item.detail?.total_cents) },
    {
      id: "unposted",
      header: "Unposted($)",
      align: "right",
      value: (item) => (item.detail ? item.detail.remittances.filter((r) => r.status !== "posted").reduce((sum, r) => sum + r.total_cents, 0) : null),
      cell: (item) => (item.detail ? money(item.detail.remittances.filter((r) => r.status !== "posted").reduce((sum, r) => sum + r.total_cents, 0)) : ""),
    },
    { id: "refund", header: "Refund($)", align: "right", value: (item) => item.row.refunded_cents ?? 0, cell: (item) => money(item.row.refunded_cents ?? 0) },
    { id: "receipts", header: "No. Of Receipt", align: "right", value: (item) => item.detail?.remittances.length ?? null },
    { id: "deposited_on", header: "Deposit Date", value: (item) => usDate(item.row.deposited_on) },
    { id: "branch", header: "A/C No.", value: (item) => branches.name(item.row.branch_id) },
    { id: "closed_at", header: "Closed On", hidden: true, value: (item) => usDate(item.row.closed_at) },
    { id: "reopen", header: "Reopen By", hidden: true, value: (item) => people.name(item.row.reopened_by) },
  ];
  return (
    <DataGrid
      label={status === "open" ? "Open Deposits" : "Closed Deposits"}
      columns={columns}
      rows={rows}
      loading={deposits.isPending}
      error={deposits.error ? messageOf(deposits.error) : undefined}
      rowKey={(item) => item.row.id}
      onRowClick={(item) => void navigate(`${DEPOSIT_PATH}/${item.row.id}`)}
      storageKey={`billing-deposits-${status}`}
      exportName={status === "open" ? "open-deposits" : "closed-deposits"}
    />
  );
}

export function DepositPage() {
  const navigate = useNavigate();
  const access = useClassicAccess();
  const canAdd = access.canWrite("billing.payments.post");
  const header = useMemo(
    () => ({
      actions: canAdd ? (
        <button type="button" className="cc-btn cc-btn-accent" onClick={() => void navigate(`${DEPOSIT_PATH}/new`)}>
          Add Deposit
        </button>
      ) : undefined,
    }),
    [canAdd, navigate],
  );
  useClassicHeader(header);
  return (
    <Tabs
      label="Deposits"
      items={[
        { id: "open", label: "Open Deposits", content: <DepositList status="open" /> },
        { id: "closed", label: "Closed Deposits", content: <DepositList status="closed" /> },
      ]}
    />
  );
}

/** Columns of the receipts in a deposit and of the "add receipt" popup. */
function receiptColumns(payers: { name: (id: string) => string }, orders: Orders): GridColumn<Remittance>[] {
  return [
    { id: "id", header: "Payment Receipt ID", hidden: true },
    { id: "reference", header: "Payment Receipt No" },
    {
      id: "order",
      header: "Order #",
      value: (row) => (row.order_ids ?? []).map((id) => orders.get(id)?.number ?? "").join(", "),
      cell: (row) => (
        <>
          {(row.order_ids ?? []).map((id, index) => (
            <span key={id}>
              {index ? ", " : ""}
              <OrderLink id={id} orders={orders} />
            </span>
          ))}
        </>
      ),
    },
    { id: "paid_on", header: "Payment Date", value: (row) => usDate(row.paid_on) },
    { id: "kind", header: "Transaction Type", value: () => "Payment" },
    { id: "from", header: "Payment From", value: () => "Insurance" },
    { id: "payer", header: "Payer", value: (row) => payers.name(row.payer_id) },
    { id: "source", header: "Payment Method", value: (row) => REMITTANCE_SOURCE[row.source] ?? row.source },
    { id: "total", header: "Payment($)", align: "right", value: (row) => row.total_cents, cell: (row) => money(row.total_cents, row.currency) },
    { id: "trace_number", header: "Check No./Ref. No." },
    { id: "status", header: "Status", value: (row) => REMITTANCE_STATUS[row.status] ?? row.status },
  ];
}

function ReceiptPicker({ depositId, onClose, onDone }: { depositId: string; onClose: () => void; onDone: () => void }) {
  const tenantId = useTenantId();
  const payers = usePayers();
  const chosen = useChosen();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const free = useQuery({
    queryKey: ["classic", "billing", "remittances", tenantId, "free"],
    retry: false,
    queryFn: () => fetchRemittances(tenantId, { limit: 200 }).then((found) => found.rows.filter((row) => !row.deposit_id)),
  });
  const rows = free.data ?? [];
  const orders = useOrders(rows.flatMap((row) => row.order_ids ?? []));
  const add = async () => {
    setBusy(true);
    setError("");
    try {
      for (const id of chosen.ids) await putInDeposit(tenantId, depositId, id);
      onDone();
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      title="Payment Receipt"
      onClose={onClose}
      width={980}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-accent" disabled={busy || !chosen.ids.length} onClick={() => void add()}>
            Add
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Close
          </button>
        </>
      }
    >
      <DataGrid
        label="Receipts not in a deposit"
        columns={[choiceColumn<Remittance>(chosen, (row) => row.id, (row) => `receipt ${row.reference}`), ...receiptColumns(payers, orders)]}
        rows={rows}
        loading={free.isPending}
        error={free.error ? messageOf(free.error) : undefined}
        rowKey={(row) => row.id}
        defaultPageSize={10}
      />
      <ErrorLine text={error} />
    </Dialog>
  );
}

/** The deposit form: new (`deposit/new`) or one deposit (`deposit/:depositId`). */
export function DepositForm() {
  const { depositId = "" } = useParams();
  const isNew = depositId === "new" || !depositId;
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const toast = useClassicToast();
  const confirm = useConfirm();
  const access = useClassicAccess();
  const payers = usePayers();
  const branches = useBranches();
  const people = usePeople();
  const [depositedOn, setDepositedOn] = useState(new Date().toISOString().slice(0, 10));
  const [branchId, setBranchId] = useState("");
  const [note, setNote] = useState("");
  const [assignee, setAssignee] = useState("");
  const [neededOn, setNeededOn] = useState("");
  const [cancelOrder, setCancelOrder] = useState(false);
  const [loadedId, setLoadedId] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [picking, setPicking] = useState(false);
  const deposit = useQuery({
    queryKey: ["classic", "billing", "deposit", tenantId, depositId],
    enabled: !isNew,
    retry: false,
    queryFn: () => fetchDeposit(tenantId, depositId),
  });
  const header = useMemo(() => ({ title: isNew ? "Add Deposit" : "Edit Deposit" }), [isNew]);
  useClassicHeader(header);
  const canPost = access.canWrite("billing.payments.post");
  const shown = deposit.data?.deposit;
  if (shown && loadedId !== shown.id) {
    setLoadedId(shown.id);
    setNote(shown.note);
    setAssignee(shown.assigned_to ?? "");
    setNeededOn(shown.needed_on ?? "");
    setCancelOrder(shown.cancel_order ?? false);
  }

  const save = async () => {
    if (isNew && !depositedOn) {
      setError("Deposit Date is required.");
      return;
    }
    setBusy(true);
    setError("");
    const kept = { note, assigned_to: assignee || null, needed_on: neededOn || null, cancel_order: cancelOrder };
    try {
      if (isNew) {
        const made = await addDeposit(tenantId, { deposited_on: depositedOn, branch_id: branchId || null, ...kept });
        toast.success("Deposit saved successfully.");
        void navigate(`${DEPOSIT_PATH}/${made.id}`, { replace: true });
      } else {
        await changeDeposit(tenantId, depositId, kept);
        toast.success("Deposit saved successfully.");
        void deposit.refetch();
      }
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  const close = async () => {
    if (!(await confirm({ title: "Close Deposit", message: "Close this deposit? No receipts can be added after." }))) return;
    try {
      await closeDeposit(tenantId, depositId);
      toast.success("Deposit closed.");
      void deposit.refetch();
    } catch (caught) {
      toast.error(messageOf(caught));
    }
  };

  const found = deposit.data;
  const open = found?.deposit.status === "open";
  const posted = found ? found.remittances.filter((r) => r.status === "posted").reduce((sum, r) => sum + r.total_cents, 0) : 0;
  const orders = useOrders((found?.remittances ?? []).flatMap((row) => row.order_ids ?? []));

  return (
    <LoadState loading={!isNew && deposit.isPending} error={deposit.error} onRetry={() => void deposit.refetch()}>
      <section className="cc-card" aria-label="Deposits">
        <div className="cc-card-head">
          <span>Deposits</span>
        </div>
        <div className="cc-card-body">
          <FormGrid>
            <TextField label="Deposit ID" disabled value={found?.deposit.number ?? ""} />
            <SelectField label="Status" disabled options={Object.entries(DEPOSIT_STATUS).map(([value, label]) => ({ value, label }))} value={found?.deposit.status ?? "open"} onChange={() => undefined} />
            <DateField label="Deposit Date" required disabled={!isNew} value={found ? found.deposit.deposited_on : depositedOn} onChange={(event) => setDepositedOn(event.target.value)} />
            <TextField label="Paid" disabled value={found ? money(found.total_cents) : ""} />
            <TextField label="Refund" disabled value={found ? money(found.deposit.refunded_cents ?? 0) : ""} />
            <TextField label="Posted" disabled value={found ? money(posted) : ""} />
            <TextField label="Unpaid" disabled value={found ? money(found.total_cents - posted) : ""} />
            <SelectField label="Assigned to" placeholder="Select" disabled={!canPost} options={people.options} value={assignee} onChange={(event) => setAssignee(event.target.value)} />
            <DateField label="Needed Date" disabled={!canPost} value={neededOn} onChange={(event) => setNeededOn(event.target.value)} />
            <TextField label="Posted By" disabled value={people.name(found?.deposit.closed_by)} />
            <DateField label="Posted Date" disabled value={day(found?.deposit.closed_at)} />
            <TextField label="Created By" disabled value={people.name(found?.deposit.created_by)} />
            <DateField label="Created On" disabled value={day(found?.deposit.created_at)} />
            <TextField label="Reopen By" disabled value={people.name(found?.deposit.reopened_by)} />
            <DateField label="Reopen Date" disabled value={day(found?.deposit.reopened_at)} />
            <SelectField
              label="A/C No."
              placeholder="Select"
              disabled={!isNew}
              options={branches.options}
              value={found ? (found.deposit.branch_id ?? "") : branchId}
              onChange={(event) => setBranchId(event.target.value)}
            />
          </FormGrid>
          <TextArea label="Description" maxLength={500} disabled={!canPost || (!isNew && !open)} value={note} onChange={(event) => setNote(event.target.value)} />
          <Checkbox label="Cancel Order Deposit" disabled={!canPost} checked={cancelOrder} onChange={(event) => setCancelOrder(event.target.checked)} />
          {!isNew && found ? (
            <>
              <h3 className="cb-section">
                Receipts{" "}
                {open && canPost ? (
                  <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setPicking(true)}>
                    Add Receipt
                  </button>
                ) : null}
              </h3>
              <DataGrid
                label="Receipts"
                columns={receiptColumns(payers, orders)}
                rows={found.remittances}
                rowKey={(row) => row.id}
                onRowClick={(row) => void navigate(`${BASE}/paymentReceipt/insurance/${row.id}`)}
                defaultPageSize={10}
                emptyText="No receipts in this deposit."
              />
            </>
          ) : null}
          <ErrorLine text={error} />
          <div className="cb-footer">
            {canPost ? (
              <button type="button" className="cc-btn cc-btn-accent" disabled={busy} onClick={() => void save()}>
                Save
              </button>
            ) : null}
            {!isNew && open && canPost ? (
              <button type="button" className="cc-btn cc-btn-accent" onClick={() => void close()}>
                Close Deposit
              </button>
            ) : null}
            <button type="button" className="cc-btn cc-btn-stroked" onClick={() => void navigate(DEPOSIT_PATH)}>
              Cancel
            </button>
          </div>
        </div>
      </section>
      {picking && found ? (
        <ReceiptPicker
          depositId={found.deposit.id}
          onClose={() => setPicking(false)}
          onDone={() => {
            setPicking(false);
            toast.success("Receipt added to the deposit.");
            void deposit.refetch();
          }}
        />
      ) : null}
    </LoadState>
  );
}

const day = (value: string | null | undefined) => (value ? value.slice(0, 10) : "");

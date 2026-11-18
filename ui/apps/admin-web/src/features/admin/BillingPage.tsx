import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router";

import { messageOf } from "../../lib/api";
import {
  cancelSubscription,
  formatMoney,
  formatWhen,
  listBillingAccounts,
  listBillingPlans,
  listInvoices,
  retryCharge,
  setTenantPlan,
  settleInvoice,
  updateBillingPlan,
  type BillingAccount,
  type BillingInvoice,
  type BillingPlan,
  type Page,
} from "./api";
import { EnterpriseDataGrid, useLocalPaging, type Column, type PageState } from "@connect/data-grid";
import { ReasonDialog } from "./ReasonDialog";
import { useStaff } from "../../app/staffAuth";

const subscriptionLabels: Record<string, string> = {
  trialing: "Trial",
  active: "Active",
  past_due: "Past due",
  canceled: "Canceled",
};

const subscriptionTones: Record<string, string> = {
  trialing: "progress",
  active: "done",
  past_due: "attention",
  canceled: "off",
};

const invoiceLabels: Record<string, string> = {
  paid: "Paid",
  failed: "Failed",
  charging: "Charging",
  uncertain: "Result unknown",
  void: "Void",
};

const invoiceTones: Record<string, string> = {
  paid: "done",
  failed: "attention",
  charging: "progress",
  uncertain: "attention",
  void: "off",
};

const formatDay = (value: string) =>
  new Date(value).toLocaleDateString(undefined, { dateStyle: "medium" });

/** The one thing staff are about to do, shown in the dialog. */
type Pending =
  | { kind: "plan"; plan: BillingPlan }
  | { kind: "set"; account: BillingAccount }
  | { kind: "cancel"; account: BillingAccount }
  | { kind: "retry"; account: BillingAccount }
  | { kind: "settle"; invoice: BillingInvoice; paid: boolean };

interface PlanDraft {
  name: string;
  description: string;
  price: string;
  trial: string;
  /** For an AI employee: whether a first hire gets a free trial. */
  trialOn: boolean;
  active: boolean;
}

export function BillingPage() {
  const { call, can } = useStaff();
  const mayManage = can("billing.manage");

  const [plans, setPlans] = useState<BillingPlan[] | null>(null);
  const [plansError, setPlansError] = useState("");

  const [query, setQuery] = useState("");
  const [applied, setApplied] = useState("");
  const [accountPaging, setAccountPaging] = useState<PageState>({ page: 0, pageSize: 25 });
  const [accounts, setAccounts] = useState<Page<BillingAccount> | null>(null);
  const [accountsError, setAccountsError] = useState("");

  const [invoiceStatus, setInvoiceStatus] = useState("");
  const [invoicePaging, setInvoicePaging] = useState<PageState>({ page: 0, pageSize: 25 });
  const [invoices, setInvoices] = useState<Page<BillingInvoice> | null>(null);
  const [invoicesError, setInvoicesError] = useState("");

  const [pending, setPending] = useState<Pending | null>(null);
  const [draft, setDraft] = useState<PlanDraft>({
    name: "",
    description: "",
    price: "",
    trial: "",
    trialOn: false,
    active: true,
  });
  const [chosenPlan, setChosenPlan] = useState("");
  const [busy, setBusy] = useState(false);
  const [dialogError, setDialogError] = useState("");
  const [notice, setNotice] = useState("");

  const loadPlans = useCallback(() => listBillingPlans(call), [call]);
  const loadAccounts = useCallback(
    () =>
      listBillingAccounts(call, applied, {
        limit: accountPaging.pageSize,
        offset: accountPaging.page * accountPaging.pageSize,
      }),
    [call, applied, accountPaging],
  );
  const loadInvoices = useCallback(
    () =>
      listInvoices(call, invoiceStatus, {
        limit: invoicePaging.pageSize,
        offset: invoicePaging.page * invoicePaging.pageSize,
      }),
    [call, invoiceStatus, invoicePaging],
  );

  useEffect(() => {
    let current = true;
    loadPlans()
      .then((found) => current && setPlans(found))
      .catch((caught: unknown) => current && setPlansError(messageOf(caught)));
    return () => {
      current = false;
    };
  }, [loadPlans]);

  useEffect(() => {
    let current = true;
    setAccountsError("");
    loadAccounts()
      .then((found) => current && setAccounts(found))
      .catch((caught: unknown) => current && setAccountsError(messageOf(caught)));
    return () => {
      current = false;
    };
  }, [loadAccounts]);

  useEffect(() => {
    let current = true;
    setInvoicesError("");
    loadInvoices()
      .then((found) => current && setInvoices(found))
      .catch((caught: unknown) => current && setInvoicesError(messageOf(caught)));
    return () => {
      current = false;
    };
  }, [loadInvoices]);

  const open = useCallback((next: Pending) => {
    setDialogError("");
    setNotice("");
    if (next.kind === "plan") {
      setDraft({
        name: next.plan.name,
        description: next.plan.description,
        price: (next.plan.monthly_price_cents / 100).toFixed(2),
        trial: String(next.plan.trial_days || 14),
        trialOn: next.plan.trial_days > 0,
        active: next.plan.active,
      });
    }
    if (next.kind === "set") setChosenPlan(next.account.subscription?.plan_id ?? "");
    setPending(next);
  }, []);

  const confirm = async (reason: string) => {
    if (!pending) return;
    setDialogError("");
    let action: () => Promise<unknown>;
    let done: string;
    if (pending.kind === "plan") {
      const cents = Math.round(Number(draft.price) * 100);
      const employee = pending.plan.kind === "employee";
      // An AI employee's trial has an on/off switch. Off is stored as 0 days.
      const trial = employee && !draft.trialOn ? 0 : Number(draft.trial);
      if (!draft.name.trim() || !Number.isFinite(cents) || cents < 0) {
        setDialogError("Enter a name and a monthly price of $0 or more.");
        return;
      }
      if (!Number.isInteger(trial) || trial < 0 || (employee && draft.trialOn && trial < 1)) {
        setDialogError(
          employee
            ? "Enter the trial as a whole number of days, 1 or more, or switch the trial off."
            : "Enter the trial as a whole number of days, 0 or more.",
        );
        return;
      }
      action = () =>
        updateBillingPlan(call, pending.plan.id, {
          name: draft.name,
          description: draft.description,
          monthly_price_cents: cents,
          trial_days: trial,
          active: draft.active,
          reason,
        });
      done = `${draft.name.trim()} was updated.`;
    } else if (pending.kind === "set") {
      if (!chosenPlan) {
        setDialogError("Choose a plan.");
        return;
      }
      action = () => setTenantPlan(call, pending.account.tenant_id, chosenPlan, reason);
      done = `The plan for ${pending.account.tenant_name} was set.`;
    } else if (pending.kind === "cancel") {
      action = () => cancelSubscription(call, pending.account.tenant_id, reason);
      done = `The subscription for ${pending.account.tenant_name} was canceled.`;
    } else if (pending.kind === "retry") {
      action = () => retryCharge(call, pending.account.tenant_id, reason);
      done = `${pending.account.tenant_name} will be charged again on the next hourly run.`;
    } else {
      action = () => settleInvoice(call, pending.invoice.id, pending.paid, reason);
      done = `The invoice for ${pending.invoice.tenant_name} was settled.`;
    }
    setBusy(true);
    try {
      await action();
      const [nextPlans, nextAccounts, nextInvoices] = await Promise.all([
        loadPlans(),
        loadAccounts(),
        loadInvoices(),
      ]);
      setPlans(nextPlans);
      setAccounts(nextAccounts);
      setInvoices(nextInvoices);
      setNotice(`${done} Recorded in the audit log.`);
      setPending(null);
    } catch (caught) {
      setDialogError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  const planColumns = useMemo<Column<BillingPlan>[]>(
    () => [
      {
        key: "name",
        header: "Plan",
        render: (plan) => (
          <>
            <strong>{plan.name}</strong>{" "}
            {plan.kind === "employee" ? (
              <span className="ad-chip" data-tone="progress">
                AI employee
              </span>
            ) : null}
            {plan.description ? (
              <>
                <br />
                <span className="ad-muted">{plan.description}</span>
              </>
            ) : null}
          </>
        ),
      },
      {
        key: "price",
        header: "Monthly price",
        render: (plan) => formatMoney(plan.monthly_price_cents),
      },
      {
        key: "trial",
        header: "Trial",
        render: (plan) =>
          plan.kind === "employee"
            ? plan.trial_days > 0
              ? `On, ${plan.trial_days} days`
              : "Off: charged at hire"
            : `${plan.trial_days} days`,
      },
      {
        key: "state",
        header: "Status",
        render: (plan) => (
          <span className="ad-chip" data-tone={plan.active ? "done" : "off"}>
            {plan.active ? "Offered" : "Retired"}
          </span>
        ),
      },
      {
        key: "action",
        header: "Action",
        align: "end",
        render: (plan) =>
          mayManage ? (
            <button type="button" className="ad-link" onClick={() => open({ kind: "plan", plan })}>
              Edit<span className="visually-hidden"> {plan.name}</span>
            </button>
          ) : null,
      },
    ],
    [mayManage, open],
  );

  const accountColumns = useMemo<Column<BillingAccount>[]>(
    () => [
      {
        key: "tenant",
        header: "Organization",
        render: (account) => (
          <>
            <strong>
              <Link to={`/admin/tenants/${account.tenant_id}`}>{account.tenant_name}</Link>
            </strong>
            <br />
            <span className="ad-muted">{account.tenant_code}</span>
          </>
        ),
      },
      {
        key: "plan",
        header: "Plan",
        render: (account) =>
          account.subscription ? (
            <>
              {account.subscription.plan_name}
              <br />
              <span className="ad-muted">
                {formatMoney(account.subscription.monthly_price_cents)} a month
              </span>
            </>
          ) : (
            <span className="ad-muted">No plan</span>
          ),
      },
      {
        key: "status",
        header: "Status",
        render: (account) =>
          account.subscription ? (
            <span className="ad-chip" data-tone={subscriptionTones[account.subscription.status]}>
              {subscriptionLabels[account.subscription.status] ?? account.subscription.status}
            </span>
          ) : null,
      },
      {
        key: "next",
        header: "Next charge",
        render: (account) => {
          const subscription = account.subscription;
          if (!subscription || subscription.status === "canceled") return "";
          if (subscription.status === "past_due") {
            return subscription.retry_at
              ? `Retry ${formatDay(subscription.retry_at)}`
              : "Waiting for a card or a retry";
          }
          return formatDay(subscription.next_charge_at);
        },
      },
      {
        key: "card",
        header: "Card",
        render: (account) =>
          account.card ? (
            `${account.card.brand || "Card"} ending ${account.card.last4}`
          ) : (
            <span className="ad-muted">None</span>
          ),
      },
      {
        key: "action",
        header: "Actions",
        align: "end",
        render: (account) => {
          if (!mayManage || account.lifecycle_status === "archived") return null;
          const status = account.subscription?.status;
          return (
            <>
              <button
                type="button"
                className="ad-link"
                onClick={() => open({ kind: "set", account })}
              >
                {account.subscription ? "Change plan" : "Set plan"}
                <span className="visually-hidden"> for {account.tenant_name}</span>
              </button>
              {status === "past_due" ? (
                <button
                  type="button"
                  className="ad-link"
                  onClick={() => open({ kind: "retry", account })}
                >
                  Retry<span className="visually-hidden"> {account.tenant_name}</span>
                </button>
              ) : null}
              {status && status !== "canceled" ? (
                <button
                  type="button"
                  className="ad-link"
                  onClick={() => open({ kind: "cancel", account })}
                >
                  Cancel<span className="visually-hidden"> {account.tenant_name}</span>
                </button>
              ) : null}
            </>
          );
        },
      },
    ],
    [mayManage, open],
  );

  const invoiceColumns = useMemo<Column<BillingInvoice>[]>(
    () => [
      {
        key: "tenant",
        header: "Organization",
        render: (invoice) => (
          <Link to={`/admin/tenants/${invoice.tenant_id}`}>{invoice.tenant_name}</Link>
        ),
      },
      {
        key: "period",
        header: "Period",
        render: (invoice) =>
          `${formatDay(invoice.period_start)} to ${formatDay(invoice.period_end)}`,
      },
      { key: "plan", header: "Plan", render: (invoice) => invoice.plan_name },
      {
        key: "amount",
        header: "Amount",
        align: "end",
        render: (invoice) => formatMoney(invoice.amount_cents),
      },
      {
        key: "status",
        header: "Status",
        render: (invoice) => (
          <>
            <span className="ad-chip" data-tone={invoiceTones[invoice.status]}>
              {invoiceLabels[invoice.status] ?? invoice.status}
            </span>
            {invoice.failure ? (
              <>
                <br />
                <span className="ad-muted">{invoice.failure}</span>
              </>
            ) : null}
            {invoice.paid_at ? (
              <>
                <br />
                <span className="ad-muted">{formatWhen(invoice.paid_at)}</span>
              </>
            ) : null}
          </>
        ),
      },
      { key: "tries", header: "Tries", align: "end", render: (invoice) => invoice.attempts },
      {
        key: "action",
        header: "Actions",
        align: "end",
        render: (invoice) =>
          mayManage && (invoice.status === "uncertain" || invoice.status === "charging") ? (
            <>
              <button
                type="button"
                className="ad-link"
                onClick={() => open({ kind: "settle", invoice, paid: true })}
              >
                It was paid<span className="visually-hidden">: {invoice.tenant_name}</span>
              </button>
              <button
                type="button"
                className="ad-link"
                onClick={() => open({ kind: "settle", invoice, paid: false })}
              >
                It was not paid<span className="visually-hidden">: {invoice.tenant_name}</span>
              </button>
            </>
          ) : null,
      },
    ],
    [mayManage, open],
  );

  const planPaging = useLocalPaging(plans);
  // Staff put an organization on an organization plan. It hires AI employees itself.
  const offered = (plans ?? []).filter((plan) => plan.active && plan.kind === "organization");

  let title: string | null = null;
  let note = "";
  let confirmLabel = "Confirm";
  if (pending?.kind === "plan") {
    const employee = pending.plan.kind === "employee";
    title = employee ? `Edit the price of ${pending.plan.name}` : `Edit the ${pending.plan.name} plan`;
    note = employee
      ? "Organizations that already hired this AI employee keep the price they have. The new price and trial apply to hires from now on."
      : "Organizations already on this plan keep the price they have. The new price applies when a plan is set from now on.";
    confirmLabel = employee ? "Save price" : "Save plan";
  } else if (pending?.kind === "set") {
    title = `Set the plan for ${pending.account.tenant_name}`;
    note = pending.account.subscription
      ? "The new plan and price apply from the next charge. Nothing is charged or refunded for the part-month."
      : "A first subscription starts with the plan's trial. The first charge is on the day the trial ends.";
    confirmLabel = "Set plan";
  } else if (pending?.kind === "cancel") {
    title = `Cancel the subscription for ${pending.account.tenant_name}?`;
    note =
      "No more charges are made. This does not suspend the organization or refund anything.";
    confirmLabel = "Cancel subscription";
  } else if (pending?.kind === "retry") {
    title = `Charge ${pending.account.tenant_name} again?`;
    note = "The saved card is charged on the next hourly run, not right now.";
    confirmLabel = "Queue the retry";
  } else if (pending?.kind === "settle") {
    title = pending.paid
      ? `Mark this ${formatMoney(pending.invoice.amount_cents)} invoice as paid?`
      : `Mark this ${formatMoney(pending.invoice.amount_cents)} invoice as not paid?`;
    note = pending.paid
      ? "Do this only after you have found the payment in FluidPay. Nothing is charged here."
      : "Do this only after you have confirmed in FluidPay that no payment exists. The card will be charged again on the next run.";
    confirmLabel = pending.paid ? "It was paid" : "It was not paid";
  }

  return (
    <>
      <div className="ad-head">
        <div>
          <h1>Billing</h1>
          <p className="ad-sub">
            Plans, each organization&apos;s subscription, and invoices. Cards are charged
            automatically every month through FluidPay. Every change here asks for a reason.
          </p>
        </div>
      </div>

      <p className="ad-notice" role="status">
        {notice}
      </p>
      {mayManage ? null : (
        <p className="ad-muted">Your role can see billing but not change it.</p>
      )}

      <div className="ad-card">
        <div className="ad-card-head">
          <h2>Plans</h2>
        </div>
        <EnterpriseDataGrid
          caption="Plans"
          columns={planColumns}
          rows={planPaging.visible}
          rowKey={(plan) => plan.id}
          total={planPaging.total}
          paging={planPaging.paging}
          onPaging={planPaging.setPaging}
          error={plansError}
          empty="No plans."
        />
      </div>

      <div className="ad-card">
        <div className="ad-card-head">
          <h2>Subscriptions</h2>
        </div>
        <div className="ad-toolbar">
          <form
            role="search"
            onSubmit={(event) => {
              event.preventDefault();
              setApplied(query);
              setAccountPaging((existing) => ({ ...existing, page: 0 }));
            }}
          >
            <label className="visually-hidden" htmlFor="billing-search">
              Search by name or code
            </label>
            <input
              id="billing-search"
              type="search"
              placeholder="Search by name or code"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
            <button type="submit" className="ad-button ad-button-quiet">
              Search
            </button>
          </form>
        </div>
        <EnterpriseDataGrid
          caption="Subscriptions"
          columns={accountColumns}
          rows={accounts ? accounts.items : null}
          rowKey={(account) => account.tenant_id}
          total={accounts?.total ?? 0}
          paging={accountPaging}
          onPaging={setAccountPaging}
          error={accountsError}
          empty="No organizations match."
        />
      </div>

      <div className="ad-card">
        <div className="ad-card-head">
          <h2>Invoices</h2>
          <div>
            <label className="visually-hidden" htmlFor="invoice-status">
              Invoice status
            </label>
            <select
              id="invoice-status"
              value={invoiceStatus}
              onChange={(event) => {
                setInvoiceStatus(event.target.value);
                setInvoicePaging((existing) => ({ ...existing, page: 0 }));
              }}
            >
              <option value="">All invoices</option>
              {Object.entries(invoiceLabels).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </div>
        </div>
        <EnterpriseDataGrid
          caption="Invoices"
          columns={invoiceColumns}
          rows={invoices ? invoices.items : null}
          rowKey={(invoice) => invoice.id}
          total={invoices?.total ?? 0}
          paging={invoicePaging}
          onPaging={setInvoicePaging}
          error={invoicesError}
          empty="No invoices yet."
        />
      </div>

      <ReasonDialog
        title={title}
        note={note}
        confirmLabel={confirmLabel}
        busy={busy}
        error={dialogError}
        onCancel={() => setPending(null)}
        onConfirm={(reason) => void confirm(reason)}
      >
        {pending?.kind === "plan" ? (
          <>
            <div className="ad-field">
              <label htmlFor="plan-name">
                {pending.plan.kind === "employee" ? "Name on invoices" : "Plan name"}
              </label>
              <input
                id="plan-name"
                type="text"
                maxLength={60}
                value={draft.name}
                onChange={(event) => setDraft({ ...draft, name: event.target.value })}
              />
            </div>
            <div className="ad-field">
              <label htmlFor="plan-description">Description</label>
              <input
                id="plan-description"
                type="text"
                maxLength={300}
                value={draft.description}
                onChange={(event) => setDraft({ ...draft, description: event.target.value })}
              />
            </div>
            <div className="ad-field">
              <label htmlFor="plan-price">Monthly price in US dollars</label>
              <input
                id="plan-price"
                type="text"
                inputMode="decimal"
                value={draft.price}
                onChange={(event) => setDraft({ ...draft, price: event.target.value })}
              />
            </div>
            {pending.plan.kind === "employee" ? (
              <label className="ad-tick">
                <input
                  type="checkbox"
                  checked={draft.trialOn}
                  onChange={(event) => setDraft({ ...draft, trialOn: event.target.checked })}
                />
                Free trial: a first hire is not charged until the trial ends. When this is off,
                the first month is charged at hire.
              </label>
            ) : null}
            {pending.plan.kind !== "employee" || draft.trialOn ? (
              <div className="ad-field">
                <label htmlFor="plan-trial">Trial length in days</label>
                <input
                  id="plan-trial"
                  type="text"
                  inputMode="numeric"
                  value={draft.trial}
                  onChange={(event) => setDraft({ ...draft, trial: event.target.value })}
                />
              </div>
            ) : null}
            <label className="ad-tick">
              <input
                type="checkbox"
                checked={draft.active}
                onChange={(event) => setDraft({ ...draft, active: event.target.checked })}
              />
              {pending.plan.kind === "employee"
                ? "Offered: organizations can hire this AI employee"
                : "Offered: staff can put organizations on this plan"}
            </label>
          </>
        ) : null}
        {pending?.kind === "set" ? (
          <div className="ad-field">
            <label htmlFor="set-plan">Plan</label>
            <select
              id="set-plan"
              value={chosenPlan}
              onChange={(event) => setChosenPlan(event.target.value)}
            >
              <option value="" disabled>
                Choose a plan
              </option>
              {offered.map((plan) => (
                <option key={plan.id} value={plan.id}>
                  {plan.name}: {formatMoney(plan.monthly_price_cents)} a month, {plan.trial_days}{" "}
                  trial days
                </option>
              ))}
            </select>
          </div>
        ) : null}
      </ReasonDialog>
    </>
  );
}

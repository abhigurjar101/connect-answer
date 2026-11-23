import { useEffect, useRef, useState } from "react";

import { useToast } from "@connect/ui-web";

import { messageOf } from "../../lib/api";
import { fetchBilling, saveBillingCard, type Billing, type CardForm } from "./api";
import { Loading } from "./Loading";
import { useWorkspace } from "../../app/WorkspaceContext";

/** FluidPay's Tokenizer, loaded from FluidPay. It draws the card fields in a frame on
 * their domain, so a card number never passes through this page or our servers. */
interface TokenizerResponse {
  status: string;
  token?: string;
  msg?: string;
}

interface TokenizerInstance {
  submit: () => void;
}

type TokenizerConstructor = new (options: {
  url: string;
  apikey: string;
  container: string;
  submission: (response: TokenizerResponse) => void;
  settings?: Record<string, unknown>;
}) => TokenizerInstance;

declare global {
  interface Window {
    Tokenizer?: TokenizerConstructor;
  }
}

const statusText: Record<string, string> = {
  trialing: "Free trial",
  active: "Active",
  past_due: "Payment needed",
  canceled: "Canceled",
};

const invoiceText: Record<string, string> = {
  paid: "Paid",
  failed: "Not paid",
  charging: "Being charged",
  uncertain: "Being checked",
  void: "Void",
};

const money = (cents: number) =>
  new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format(cents / 100);

const day = (value: string) =>
  new Date(value).toLocaleDateString(undefined, { dateStyle: "medium" });

function loadTokenizer(base: string): Promise<TokenizerConstructor> {
  if (window.Tokenizer) return Promise.resolve(window.Tokenizer);
  return new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = `${base.replace(/\/$/, "")}/tokenizer/tokenizer.js`;
    script.async = true;
    script.onload = () =>
      window.Tokenizer ? resolve(window.Tokenizer) : reject(new Error("card form missing"));
    script.onerror = () => reject(new Error("card form blocked"));
    document.head.append(script);
  });
}

interface CardEntryProps {
  form: CardForm;
  busy: boolean;
  onToken: (token: string) => void;
  onProblem: (message: string) => void;
  onCancel: () => void;
  /** The words on the button that sends the card. "Save card" unless given. */
  saveLabel?: string;
}

export function CardEntry({ form, busy, onToken, onProblem, onCancel, saveLabel }: CardEntryProps) {
  const tokenizer = useRef<TokenizerInstance | null>(null);
  const [ready, setReady] = useState(false);
  // The newest callbacks, so the card form is built once and still reaches them.
  const handlers = useRef({ onToken, onProblem });
  handlers.current = { onToken, onProblem };

  useEffect(() => {
    let current = true;
    loadTokenizer(form.url)
      .then((Tokenizer) => {
        if (!current) return;
        tokenizer.current = new Tokenizer({
          url: form.url,
          apikey: form.public_key,
          container: "#billing-card-form",
          submission: (response) => {
            if (response.status === "success" && response.token) {
              handlers.current.onToken(response.token);
            } else if (response.status === "validation") {
              handlers.current.onProblem("Check the card number, expiry date, and security code.");
            } else {
              handlers.current.onProblem("The card could not be read. Try again.");
            }
          },
          settings: { payment: { types: ["card"] } },
        });
        setReady(true);
      })
      .catch(() => {
        if (current) {
          handlers.current.onProblem(
            "The secure card form did not load. Check your connection and try again.",
          );
        }
      });
    return () => {
      current = false;
    };
  }, [form.url, form.public_key]);

  return (
    <div className="ws-form">
      <p className="ws-muted">
        Card details go straight to FluidPay, our payment provider. Connect Answer never sees or
        stores your card number.
      </p>
      <div id="billing-card-form" className="ws-card-form" />
      <div className="ws-actions">
        <button
          type="button"
          className="button"
          disabled={!ready || busy}
          onClick={() => tokenizer.current?.submit()}
        >
          {busy ? "Saving..." : (saveLabel ?? "Save card")}
        </button>
        <button type="button" className="button button-secondary" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </div>
  );
}

export function BillingPage() {
  const { tenant, canManage } = useWorkspace();
  const [data, setData] = useState<Billing | null>(null);
  const [loadError, setLoadError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [entering, setEntering] = useState(false);
  const [busy, setBusy] = useState(false);
  const toast = useToast();

  useEffect(() => {
    if (!canManage) return undefined;
    let current = true;
    setData(null);
    setLoadError("");
    fetchBilling(tenant.id)
      .then((found) => {
        if (current) setData(found);
      })
      .catch((caught: unknown) => {
        if (current) setLoadError(messageOf(caught));
      });
    return () => {
      current = false;
    };
  }, [tenant.id, canManage, attempt]);

  const save = async (token: string) => {
    setBusy(true);
    try {
      const saved = await saveBillingCard(tenant.id, token);
      setData(saved);
      setEntering(false);
      toast.success(
        saved.card ? `Your card ending in ${saved.card.last4} was saved.` : "Your card was saved.",
      );
    } catch (caught) {
      // No "Try again": the token from the secure card form works once, so sending it again
      // cannot succeed. The person enters the card again instead.
      toast.error(`Your card was not saved. ${messageOf(caught)}`);
    } finally {
      setBusy(false);
    }
  };

  if (!canManage) {
    return (
      <section className="panel">
        <h1>Billing</h1>
        <p className="ws-muted">Only an administrator of your organization can see billing.</p>
      </section>
    );
  }

  const subscription = data?.subscription ?? null;
  const card = data?.card ?? null;
  return (
    <section className="panel">
      <h1>Billing</h1>
      <p className="lede">
        Your plan, the card we charge each month, and your invoices. AI employees you hire are
        charged separately, each on the day you hired it.
      </p>

      {data === null ? (
        <Loading what="Billing" error={loadError} onRetry={() => setAttempt((count) => count + 1)} />
      ) : null}

      {data ? (
        <>
          <h2>Plan</h2>
          {subscription ? (
            <dl className="ws-facts">
              <dt>Plan</dt>
              <dd>{subscription.plan_name}</dd>
              <dt>Price</dt>
              <dd>{money(subscription.monthly_price_cents)} a month</dd>
              <dt>Status</dt>
              <dd>{statusText[subscription.status] ?? subscription.status}</dd>
              {subscription.status === "trialing" || subscription.status === "active" ? (
                <>
                  <dt>{subscription.status === "trialing" ? "First charge" : "Next charge"}</dt>
                  <dd>{day(subscription.next_charge_at)}</dd>
                </>
              ) : null}
            </dl>
          ) : (
            <p className="ws-muted">
              No plan has been set for your organization yet. Our team will set one with you.
            </p>
          )}
          {subscription?.status === "past_due" ? (
            <p className="error" role="alert">
              Your last payment did not go through. Save a working card and we will try again
              within the hour.
            </p>
          ) : null}

          <h2>Card</h2>
          {card ? (
            <p>
              {card.brand ? card.brand.charAt(0).toUpperCase() + card.brand.slice(1) : "Card"}{" "}
              ending in {card.last4}
              {card.expires ? `, expires ${card.expires}` : ""}
            </p>
          ) : (
            <p className="ws-muted">No card saved.</p>
          )}
          {entering ? (
            <CardEntry
              form={data.card_form}
              busy={busy}
              onToken={(token) => void save(token)}
              onProblem={(text) => toast.error(text)}
              onCancel={() => setEntering(false)}
            />
          ) : data.card_form.enabled ? (
            <div className="ws-actions">
              <button type="button" className="button" onClick={() => setEntering(true)}>
                {card ? "Replace card" : "Add a card"}
              </button>
            </div>
          ) : (
            <p className="ws-muted">Card payments are not available yet.</p>
          )}

          <h2>Invoices</h2>
          {data.invoices.length === 0 ? (
            <p className="ws-muted">No invoices yet.</p>
          ) : (
            <div className="ws-table-wrap">
              <table className="ws-table">
                <thead>
                  <tr>
                    <th scope="col">Period</th>
                    <th scope="col">Plan</th>
                    <th scope="col">Amount</th>
                    <th scope="col">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {data.invoices.map((invoice) => (
                    <tr key={invoice.id}>
                      <td>
                        {day(invoice.period_start)} to {day(invoice.period_end)}
                      </td>
                      <td>{invoice.plan_name}</td>
                      <td>{money(invoice.amount_cents)}</td>
                      <td>
                        {invoiceText[invoice.status] ?? invoice.status}
                        {invoice.status === "failed" && invoice.failure ? (
                          <>
                            <br />
                            <span className="ws-muted">{invoice.failure}</span>
                          </>
                        ) : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      ) : null}
    </section>
  );
}

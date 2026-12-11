import { useCallback, useEffect, useState, type FormEvent } from "react";

import { Field, useToast } from "@connect/ui-web";
import { messageOf } from "../../lib/api";
import { useWorkspace } from "../../app/WorkspaceContext";
import {
  addMailbox,
  checkExtraShared,
  clearMailboxPause,
  connectExtraGoogle,
  connectExtraMicrosoft,
  disconnectExtra,
  fetchDeliverability,
  fetchMailboxes,
  removeMailbox,
  saveExtraGoogle,
  updateMailbox,
  type Deliverability,
  type MailboxDetails,
  type MailboxHealth,
  type MailboxItem,
} from "./scaleApi";
import { Loading, Notice, when } from "./parts";

const stateText: Record<string, string> = {
  none: "Not connected",
  app_saved: "Ready to sign in",
  connected: "Connected",
  needs_reconnect: "Needs attention",
  needs_it_setup: "Waiting for IT",
};

const stateTone: Record<string, string> = {
  none: "quiet",
  app_saved: "accent",
  connected: "good",
  needs_reconnect: "accent",
  needs_it_setup: "accent",
};

const emptyDetails: MailboxDetails = { label: "", from_name: "", signature: "", daily_cap: 25 };

function percent(value: number | null): string {
  if (value === null) return "-";
  return `${(value * 100).toFixed(value < 0.01 ? 2 : 1)}%`;
}

/** Mailboxes besides the main one: each with its own From name, signature and daily limit.
 *  A campaign picks which one it sends from; the default sequence keeps the main one. */
export function OtherMailboxes({ canManage, onChanged }: { canManage: boolean; onChanged: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useToast();
  const [items, setItems] = useState<MailboxItem[] | null>(null);
  const [error, setError] = useState("");
  const [adding, setAdding] = useState(false);
  const [busy, setBusy] = useState("");

  const load = useCallback(async () => {
    setItems((await fetchMailboxes(tenant.id)).items);
  }, [tenant.id]);

  const retry = useCallback(() => {
    setError("");
    load().catch((caught: unknown) => setError(messageOf(caught)));
  }, [load]);

  useEffect(() => {
    retry();
  }, [retry]);

  const run = async (name: string, work: () => Promise<string>) => {
    setBusy(name);
    try {
      const done = await work();
      if (done) toast.success(done);
      await load();
      onChanged();
    } catch (caught) {
      toast.error(`That didn't work. ${messageOf(caught)}`, { label: "Try again", run: () => void run(name, work) });
    } finally {
      setBusy("");
    }
  };

  if (!items) return <Loading what="Your other mailboxes" error={error} onRetry={retry} />;
  const extras = items.filter((item) => !item.is_default);

  return (
    <section className="ad-card ad-card-pad sam-card" aria-labelledby="mb-others-title">
      <div className="sam-row-head">
        <h2 id="mb-others-title">Other mailboxes</h2>
        {canManage && !adding ? (
          <button type="button" className="button button-secondary" onClick={() => setAdding(true)}>
            Add a mailbox
          </button>
        ) : null}
      </div>
      <p className="ws-muted">
        Campaigns can send from another mailbox, each with its own From name, signature and daily limit. The
        limit counts every campaign on that mailbox. The default sequence always uses the main mailbox above.
      </p>
      {adding ? (
        <DetailsForm
          initial={emptyDetails}
          submitLabel="Add mailbox"
          busy={busy === "add"}
          onCancel={() => setAdding(false)}
          onSubmit={(values) =>
            void run("add", async () => {
              await addMailbox(tenant.id, values);
              setAdding(false);
              return `${values.label} added. Connect it next.`;
            })
          }
        />
      ) : null}
      {extras.length === 0 && !adding ? <p>No other mailboxes yet.</p> : null}
      {extras.map((item) => (
        <ExtraMailbox key={item.id} item={item} canManage={canManage} busy={busy} run={run} />
      ))}
    </section>
  );
}

function DetailsForm({
  initial,
  submitLabel,
  busy,
  onSubmit,
  onCancel,
}: {
  initial: MailboxDetails;
  submitLabel: string;
  busy: boolean;
  onSubmit: (values: MailboxDetails) => void;
  onCancel: () => void;
}) {
  const [values, setValues] = useState<MailboxDetails>(initial);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    onSubmit(values);
  };
  return (
    <form className="sam-confirm" onSubmit={submit} noValidate>
      <Field
        id="mbx-label"
        label="Name"
        placeholder="Sales team"
        value={values.label}
        onChange={(event) => setValues({ ...values, label: event.target.value })}
      />
      <Field
        id="mbx-from"
        label="From name"
        placeholder="Pat at Example Co"
        value={values.from_name}
        onChange={(event) => setValues({ ...values, from_name: event.target.value })}
      />
      <div className="ws-field">
        <label htmlFor="mbx-signature">Signature (goes under each campaign email, above the footer)</label>
        <textarea
          id="mbx-signature"
          className="ws-input"
          rows={3}
          value={values.signature}
          onChange={(event) => setValues({ ...values, signature: event.target.value })}
        />
      </div>
      <Field
        id="mbx-cap"
        label="Emails a day from this mailbox"
        type="number"
        min={1}
        max={200}
        value={String(values.daily_cap)}
        onChange={(event) => setValues({ ...values, daily_cap: Number(event.target.value) || 0 })}
      />
      <div className="ws-actions">
        <button type="submit" className="button" disabled={busy || !values.label.trim()}>
          {busy ? "Saving..." : submitLabel}
        </button>
        <button type="button" className="ws-link" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}

function ExtraMailbox({
  item,
  canManage,
  busy,
  run,
}: {
  item: MailboxItem;
  canManage: boolean;
  busy: string;
  run: (name: string, work: () => Promise<string>) => Promise<void>;
}) {
  const { tenant } = useWorkspace();
  const [panel, setPanel] = useState<"" | "edit" | "google" | "microsoft" | "remove">("");
  const [clientId, setClientId] = useState("");
  const [secret, setSecret] = useState("");
  const [shared, setShared] = useState("");
  const connection = item.connection;
  const state = connection.state;
  const signedIn = state !== "none" && state !== "app_saved";

  const go = (url: string) => {
    window.location.assign(url);
    return "";
  };

  return (
    <article className="sam-mailbox" aria-label={item.label}>
      <div className="sam-row-head">
        <h3>
          {item.label}{" "}
          <span className="ws-chip" data-tone={stateTone[state] ?? "quiet"}>
            {stateText[state] ?? state}
          </span>
        </h3>
      </div>
      <p>
        {connection.address ? (
          <>
            Sends from <strong>{connection.address}</strong> as <strong>{item.from_name || "your From name"}</strong>,
            at most {item.daily_cap} emails a day.
          </>
        ) : (
          <>Not connected yet. At most {item.daily_cap} emails a day once it is.</>
        )}{" "}
        {item.campaigns.length
          ? `Used by: ${item.campaigns.join(", ")}.`
          : "No campaign sends from it yet."}
      </p>
      {canManage ? (
        <div className="ws-actions">
          {!signedIn && connection.microsoft_available ? (
            <button type="button" className="button" onClick={() => setPanel("microsoft")}>
              Connect with Microsoft
            </button>
          ) : null}
          {!signedIn ? (
            <button type="button" className="button button-secondary" onClick={() => setPanel("google")}>
              Connect with Google
            </button>
          ) : null}
          {state === "needs_it_setup" ? (
            <button
              type="button"
              className="button"
              disabled={busy !== ""}
              onClick={() =>
                void run("check", async () => {
                  await checkExtraShared(tenant.id, item.id);
                  return `Sam can send from ${connection.address} now.`;
                })
              }
            >
              Check again
            </button>
          ) : null}
          <button type="button" className="ws-link" onClick={() => setPanel("edit")}>
            Edit<span className="visually-hidden"> {item.label}</span>
          </button>
          {state !== "none" ? (
            <button
              type="button"
              className="ws-link"
              disabled={busy !== ""}
              onClick={() =>
                void run("disconnect", async () => {
                  await disconnectExtra(tenant.id, item.id);
                  return `${item.label} disconnected.`;
                })
              }
            >
              Disconnect<span className="visually-hidden"> {item.label}</span>
            </button>
          ) : null}
          <button type="button" className="ws-link" onClick={() => setPanel("remove")}>
            Remove<span className="visually-hidden"> {item.label}</span>
          </button>
        </div>
      ) : null}
      {panel === "edit" ? (
        <DetailsForm
          initial={{
            label: item.label,
            from_name: item.from_name,
            signature: item.signature,
            daily_cap: item.daily_cap,
          }}
          submitLabel="Save"
          busy={busy === "edit"}
          onCancel={() => setPanel("")}
          onSubmit={(values) =>
            void run("edit", async () => {
              await updateMailbox(tenant.id, item.id, values);
              setPanel("");
              return `${values.label} saved.`;
            })
          }
        />
      ) : null}
      {panel === "microsoft" ? (
        <form
          className="sam-confirm"
          onSubmit={(event) => {
            event.preventDefault();
            void run("microsoft", async () =>
              go(
                (
                  await connectExtraMicrosoft(tenant.id, item.id, {
                    mailbox_type: shared.trim() ? "shared" : "own",
                    shared_address: shared.trim(),
                    read_replies: true,
                    login_hint: "",
                  })
                ).url,
              ),
            );
          }}
        >
          <Field
            id={`mbx-shared-${item.id}`}
            label="Shared mailbox address (leave empty to send from your own)"
            type="email"
            value={shared}
            onChange={(event) => setShared(event.target.value)}
          />
          <div className="ws-actions">
            <button type="submit" className="button" disabled={busy !== ""}>
              Sign in with Microsoft
            </button>
            <button type="button" className="ws-link" onClick={() => setPanel("")}>
              Cancel
            </button>
          </div>
        </form>
      ) : null}
      {panel === "google" ? (
        <form
          className="sam-confirm"
          onSubmit={(event) => {
            event.preventDefault();
            void run("google", async () => {
              await saveExtraGoogle(tenant.id, item.id, { client_id: clientId, client_secret: secret });
              return go((await connectExtraGoogle(tenant.id, item.id)).url);
            });
          }}
        >
          <p className="ws-muted">
            Use the Google Cloud client set up for your main mailbox, or another one. Add{" "}
            <code>{connection.redirect_uri}</code> to it as an authorized redirect URI.
          </p>
          <Field
            id={`mbx-client-${item.id}`}
            label="Client ID"
            value={clientId}
            onChange={(event) => setClientId(event.target.value)}
          />
          <Field
            id={`mbx-secret-${item.id}`}
            label="Client secret"
            type="password"
            autoComplete="off"
            value={secret}
            onChange={(event) => setSecret(event.target.value)}
          />
          <div className="ws-actions">
            <button type="submit" className="button" disabled={busy !== "" || !clientId || !secret}>
              Save and sign in with Google
            </button>
            <button type="button" className="ws-link" onClick={() => setPanel("")}>
              Cancel
            </button>
          </div>
        </form>
      ) : null}
      {panel === "remove" ? (
        <div className="sam-confirm">
          <p>Remove {item.label}? Its sign-in is forgotten. Emails already sent stay sent.</p>
          <div className="ws-actions">
            <button
              type="button"
              className="button button-secondary"
              disabled={busy !== ""}
              onClick={() =>
                void run("remove", async () => {
                  await removeMailbox(tenant.id, item.id);
                  return `${item.label} removed.`;
                })
              }
            >
              Yes, remove
            </button>
            <button type="button" className="ws-link" onClick={() => setPanel("")}>
              Keep it
            </button>
          </div>
        </div>
      ) : null}
    </article>
  );
}

/** Per mailbox: whether its domain is set up so mail is trusted, how it is doing, whether
 *  Sam paused it, and whether it has room for what its campaigns will need. */
export function DeliverabilityPanel({ canManage }: { canManage: boolean }) {
  const { tenant } = useWorkspace();
  const toast = useToast();
  const [found, setFound] = useState<Deliverability | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");

  const retry = useCallback(() => {
    setError("");
    fetchDeliverability(tenant.id)
      .then(setFound)
      .catch((caught: unknown) => setError(messageOf(caught)));
  }, [tenant.id]);

  useEffect(() => {
    retry();
  }, [retry]);

  const clear = async (mailbox: MailboxHealth) => {
    setBusy(mailbox.key);
    try {
      setFound(await clearMailboxPause(tenant.id, mailbox.key));
      toast.success("The pause is cleared. Resume each campaign from its page.");
    } catch (caught) {
      toast.error(`The pause was not cleared. ${messageOf(caught)}`);
    } finally {
      setBusy("");
    }
  };

  if (!found) return <Loading what="Deliverability" error={error} onRetry={retry} />;
  const rules = found.rules;
  return (
    <section className="ad-card ad-card-pad sam-card" aria-labelledby="dl-title">
      <h2 id="dl-title">Deliverability</h2>
      <p className="ws-muted">
        Sam pauses a mailbox&apos;s campaigns when more than {percent(rules.bounce_rate)} of its emails bounce, or{" "}
        {percent(rules.complaint_rate)} draw a complaint, over the last 7 days once {rules.min_sends} emails went.
        The default sequence is never paused; you see a warning instead.
      </p>
      {found.mailboxes.map((mailbox) => (
        <article key={mailbox.key} className="sam-mailbox" aria-label={`Deliverability of ${mailbox.label}`}>
          <h3>
            {mailbox.label}
            {mailbox.address ? <span className="ws-muted"> · {mailbox.address}</span> : null}
          </h3>
          {mailbox.paused ? (
            <div className="ws-banner" role="alert">
              <p>
                <strong>Sam paused the campaigns on this mailbox</strong>
                {mailbox.paused_at ? ` on ${when(mailbox.paused_at)}` : ""}. {mailbox.pause_reason}
              </p>
              <p>{mailbox.fix}</p>
              {canManage ? (
                <button
                  type="button"
                  className="button button-secondary"
                  disabled={busy !== ""}
                  onClick={() => void clear(mailbox)}
                >
                  {busy === mailbox.key ? "Clearing..." : "Clear the pause"}
                </button>
              ) : null}
            </div>
          ) : null}
          {mailbox.warning ? <Notice>{mailbox.warning}</Notice> : null}
          {mailbox.domain ? (
            <ul className="ws-list" aria-label={`Domain checks for ${mailbox.domain}`}>
              {mailbox.checks.map((check) => (
                <li key={check.name}>
                  <span className="ws-chip" data-tone={check.state === "ok" ? "good" : check.state === "missing" ? "accent" : "quiet"}>
                    {check.name}: {check.state === "ok" ? "set up" : check.state === "missing" ? "missing" : "not checked yet"}
                  </span>{" "}
                  {check.fix}
                </li>
              ))}
            </ul>
          ) : (
            <p className="ws-muted">Connect this mailbox to check its domain.</p>
          )}
          <table className="ws-table" aria-label={`Rates for ${mailbox.label}`}>
            <thead>
              <tr>
                <th scope="col">Last</th>
                <th scope="col">Emails</th>
                <th scope="col">Bounced</th>
                <th scope="col">Complaints</th>
                <th scope="col">Unsubscribed</th>
              </tr>
            </thead>
            <tbody>
              {mailbox.rates.map((rates) => (
                <tr key={rates.days}>
                  <td>{rates.days} days</td>
                  <td>{rates.sends}</td>
                  <td>
                    {rates.bounces} ({percent(rates.bounce_rate)})
                  </td>
                  <td>
                    {rates.complaints} ({percent(rates.complaint_rate)})
                  </td>
                  <td>
                    {rates.unsubscribes} ({percent(rates.unsubscribe_rate)})
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {mailbox.forecast ? (
            <p>
              Next {mailbox.forecast.days} days: at most {mailbox.forecast.peak} emails on one day
              {mailbox.forecast.peak_day ? ` (${mailbox.forecast.peak_day})` : ""}, against a limit of{" "}
              {mailbox.forecast.daily_cap} a day.
            </p>
          ) : null}
          {mailbox.forecast?.warning ? <Notice>{mailbox.forecast.warning}</Notice> : null}
        </article>
      ))}
    </section>
  );
}

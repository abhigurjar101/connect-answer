import { useCallback, useEffect, useState } from "react";

import { useToast } from "@connect/ui-web";

import { messageOf } from "../../lib/api";
import { useWorkspace } from "../../app/WorkspaceContext";
import {
  fetchEmails,
  fetchGroups,
  fetchSend,
  pauseSending,
  runSendTo,
  sendTestOf,
  startSending,
  type Group,
  type RunOutcome,
  type SavedEmail,
  type SendOverview,
} from "./api";
import { Loading, when } from "./parts";

const statusText = {
  sending: "Sending",
  sent: "Sent",
  failed: "Failed",
  skipped: "Left out",
  // Stuck while sending. Sam looks in the mailbox's Sent folder and never sends it twice.
  unknown: "Unknown — checking Sent folder",
} as const;
const statusTone = {
  sending: "accent",
  sent: "good",
  failed: "quiet",
  skipped: "quiet",
  unknown: "accent",
} as const;

function Stat({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="sam-stat">
      <span>{label}</span>
      <strong>{value}</strong>
      {note ? <small>{note}</small> : null}
    </div>
  );
}

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

export function SendTab({
  canManage,
  go,
  onChanged,
}: {
  canManage: boolean;
  go: (tab: "email" | "mailbox" | "settings" | "leads") => void;
  onChanged: () => void;
}) {
  const { tenant } = useWorkspace();
  const [data, setData] = useState<SendOverview | null>(null);
  const [busy, setBusy] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [loadError, setLoadError] = useState("");
  const toast = useToast();
  const [outcome, setOutcome] = useState<RunOutcome | null>(null);
  const [groups, setGroups] = useState<Group[]>([]);
  const [emails, setEmails] = useState<SavedEmail[]>([]);
  // "" sends to every waiting lead; otherwise a group's id.
  const [audience, setAudience] = useState("");
  // "" lets each lead get its own, its group's or the default email.
  const [emailChoice, setEmailChoice] = useState("");

  const load = useCallback(async () => {
    setData(await fetchSend(tenant.id));
    const [found, saved] = await Promise.all([fetchGroups(tenant.id), fetchEmails(tenant.id)]);
    setGroups(found);
    setEmails(saved.items);
  }, [tenant.id]);

  const retryLoad = useCallback(() => {
    setLoadError("");
    load().catch((caught: unknown) => setLoadError(messageOf(caught)));
  }, [load]);

  useEffect(() => {
    load().catch((caught: unknown) => setLoadError(messageOf(caught)));
  }, [load]);

  /** Loads again after a change, saying so if that fails. */
  const refresh = () =>
    load().catch((caught: unknown) =>
      toast.error(`This page didn't refresh. ${messageOf(caught)}`, { label: "Try again", run: retryLoad }),
    );

  const test = async () => {
    setBusy("test");
    setOutcome(null);
    try {
      const sent = await sendTestOf(tenant.id, emailChoice || null);
      toast.success(`A test email is on its way to ${sent.to_address}. It can take a minute.`);
    } catch (caught) {
      toast.error(`The test email was not sent. ${messageOf(caught)}`, { label: "Try again", run: () => void test() });
      return;
    } finally {
      setBusy("");
    }
    void refresh();
  };

  const toggle = async (start: boolean) => {
    setBusy("toggle");
    setOutcome(null);
    try {
      setData(await (start ? startSending(tenant.id) : pauseSending(tenant.id)));
      toast.success(
        start
          ? "Sam is running. It sends on your sending days, inside your sending hours, up to the daily limit."
          : "Sam is paused. Nothing more will be sent until you start it again.",
      );
      onChanged();
    } catch (caught) {
      toast.error(`${start ? "Sam did not start." : "Sam was not paused."} ${messageOf(caught)}`, {
        label: "Try again",
        run: () => void toggle(start),
      });
    } finally {
      setBusy("");
    }
  };

  const run = async () => {
    setBusy("run");
    setConfirming(false);
    setOutcome(null);
    try {
      const result = await runSendTo(tenant.id, {
        group_id: audience || null,
        template_id: emailChoice || null,
      });
      setOutcome(result);
      setData(result.overview);
      onChanged();
      if (result.failed > 0 && result.sent === 0) {
        toast.error(`None of the ${plural(result.failed, "email", "emails")} went through. The details are below.`);
      } else {
        toast.success(`Sam sent ${plural(result.sent, "email", "emails")}.`);
      }
    } catch (caught) {
      // No "Try again" here: some emails may have gone out. The refreshed page shows what was sent.
      toast.error(`The run stopped. ${messageOf(caught)} Check what was sent before you send again.`);
      void refresh();
    } finally {
      setBusy("");
    }
  };

  if (!data) return <Loading what="Sending" error={loadError} onRetry={retryLoad} />;
  const blocked = data.blockers.length > 0;
  const testBlocked = (data.test_blockers ?? data.blockers).length > 0;
  const count = data.next_run;
  const chosenGroup = groups.find((group) => group.id === audience);
  const label = data.test_mode
    ? `Send ${plural(count, "sample email", "sample emails")}`
    : chosenGroup
      ? `Send to ${chosenGroup.name}`
      : `Send to ${plural(count, "lead", "leads")}`;

  return (
    <>
      {data.test_mode ? (
        <p className="ws-banner" role="status">
          <strong>Test mode is on.</strong> Sam sends up to 3 sample emails to{" "}
          <strong>{data.test_address || "your test address"}</strong> and contacts nobody. To email
          your leads, turn test mode off in{" "}
          <button type="button" className="ws-link" onClick={() => go("settings")}>
            Settings
          </button>
          .
        </p>
      ) : null}

      <div className="sam-stats">
        <Stat
          label="Waiting for a first email"
          value={String(data.waiting)}
          note={data.waiting === 1 ? "lead" : "leads"}
        />
        <Stat
          label="Follow-ups due"
          value={String(data.follow_ups_due)}
          note="ready to go"
        />
        <Stat
          label="Sent today"
          value={`${data.sent_today} of ${data.daily_cap}`}
          note={`${data.remaining_today} left today`}
        />
      </div>

      {canManage ? (
        <section className="ad-card ad-card-pad sam-card" aria-labelledby="auto-title">
          <div className="sam-row-head">
            <h2 id="auto-title">Let Sam send by itself</h2>
            <span className="ws-chip" data-tone={data.running ? "good" : "quiet"}>
              {data.running ? "Running" : "Paused"}
            </span>
          </div>
          <p className="ws-muted">
            Sam sends on your sending days, inside your sending hours, up to your daily limit,
            and follows up after the gap. Pause any time. Nothing is deleted.
          </p>
          {data.running ? (
            <button
              type="button"
              className="button button-secondary"
              disabled={busy !== ""}
              onClick={() => void toggle(false)}
            >
              {busy === "toggle" ? "Pausing..." : "Pause Sam"}
            </button>
          ) : (
            <button
              type="button"
              className="button"
              disabled={busy !== "" || blocked || data.test_mode}
              onClick={() => void toggle(true)}
            >
              {busy === "toggle" ? "Starting..." : "Start Sam"}
            </button>
          )}
          {!data.running && data.test_mode ? (
            <p className="ws-muted">Turn test mode off in Settings first.</p>
          ) : null}
          {!data.running && !data.test_mode && blocked ? (
            <p className="ws-muted">Sam can&apos;t start yet: {data.blockers.join(" ")}</p>
          ) : null}
        </section>
      ) : null}

      <section className="ad-card ad-card-pad sam-card" aria-labelledby="send-title">
        <h2 id="send-title">Send</h2>
        {blocked ? (
          <>
            <p>Before Sam can send:</p>
            <ul className="sam-todo">
              {data.blockers.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
            <div className="ws-actions">
              <button type="button" className="ws-link" onClick={() => go("mailbox")}>
                Mailbox
              </button>
              <button type="button" className="ws-link" onClick={() => go("email")}>
                Email
              </button>
              <button type="button" className="ws-link" onClick={() => go("settings")}>
                Settings
              </button>
            </div>
          </>
        ) : (
          <p className="ws-muted">
            Send now sends what is due: follow-ups first, then first emails. Every email has your
            name, your address and a link to unsubscribe. Sam never sends to anyone who
            unsubscribed or was marked do not contact.
          </p>
        )}

        <div className="ws-row">
          <div className="ws-field">
            <label htmlFor="send-who">Who</label>
            <select
              id="send-who"
              className="ws-select"
              value={audience}
              onChange={(event) => setAudience(event.target.value)}
            >
              <option value="">Everyone waiting, and follow-ups that are due</option>
              {groups.map((group) => (
                <option key={group.id} value={group.id}>
                  First emails to the group {group.name} ({group.size})
                </option>
              ))}
            </select>
          </div>
          <div className="ws-field">
            <label htmlFor="send-which">Which email</label>
            <select
              id="send-which"
              className="ws-select"
              value={emailChoice}
              onChange={(event) => setEmailChoice(event.target.value)}
            >
              <option value="">Each lead&apos;s own, its group&apos;s, or the default</option>
              {emails.map((email) => (
                <option key={email.id} value={email.id}>
                  {email.name} for all of them
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="ws-actions">
          <button
            type="button"
            className="button button-secondary"
            disabled={busy !== "" || testBlocked}
            onClick={() => void test()}
          >
            {busy === "test" ? "Sending..." : "Send me a test email"}
          </button>
          {canManage ? (
            <button
              type="button"
              className="button"
              disabled={busy !== "" || blocked || count === 0}
              onClick={() => (data.test_mode ? void run() : setConfirming(true))}
            >
              {busy === "run" ? "Sending..." : label}
            </button>
          ) : null}
        </div>
        {!canManage ? (
          <p className="ws-muted">Only an administrator can send to leads.</p>
        ) : null}
        {!blocked && count === 0 && canManage ? (
          <p className="ws-muted">
            {data.waiting === 0 ? (
              <>
                No leads are waiting.{" "}
                <button type="button" className="ws-link" onClick={() => go("leads")}>
                  Add leads
                </button>
              </>
            ) : (
              "Today's limit is used up. Sam can send more tomorrow, or raise the limit in Settings."
            )}
          </p>
        ) : null}

        {confirming ? (
          <div className="sam-confirm">
            <p>
              Email{" "}
              <strong>
                {chosenGroup
                  ? `the waiting leads in ${chosenGroup.name}`
                  : plural(count, "lead", "leads")}
              </strong>{" "}
              now? This sends real email from your mailbox and cannot be undone.
            </p>
            <div className="ws-actions">
              <button type="button" className="button" onClick={() => void run()}>
                Yes, send
              </button>
              <button type="button" className="ws-link" onClick={() => setConfirming(false)}>
                Cancel
              </button>
            </div>
          </div>
        ) : null}
      </section>

      {outcome ? (
        <section className="sam-result-box" role="status">
          <strong>
            {outcome.test ? "Test run finished" : "Run finished"}: {plural(outcome.sent, "email", "emails")}{" "}
            sent
          </strong>
          <ul>
            {outcome.failed > 0 ? <li>{outcome.failed} did not go through.</li> : null}
            {outcome.skipped > 0 ? (
              <li>
                {outcome.skipped} left out because details the email needs, such as a first name,
                were missing.
              </li>
            ) : null}
            {outcome.stopped && outcome.stopped !== "failed" ? (
              <li>Sam stopped early: {outcome.stopped}</li>
            ) : null}
          </ul>
        </section>
      ) : null}

      <section className="ad-card ad-card-pad sam-card" aria-labelledby="recent-title">
        <h2 id="recent-title">Recent emails</h2>
        {data.recent.length === 0 ? (
          <p className="ws-muted">Nothing sent yet.</p>
        ) : (
          <div className="ws-table-wrap">
            <table className="ws-table">
              <thead>
                <tr>
                  <th scope="col">When</th>
                  <th scope="col">To</th>
                  <th scope="col">Subject</th>
                  <th scope="col">Status</th>
                </tr>
              </thead>
              <tbody>
                {data.recent.map((row) => (
                  <tr key={row.id}>
                    <td>{when(row.created_at)}</td>
                    <td>{row.to_address}</td>
                    <td>{row.subject}</td>
                    <td>
                      <span className="ws-chip" data-tone={statusTone[row.status]}>
                        {statusText[row.status]}
                      </span>
                      {row.is_test ? (
                        <span className="ws-chip" data-tone="quiet">
                          Test
                        </span>
                      ) : null}
                      {row.status === "failed" && row.error ? (
                        <p className="ws-muted">{row.error}</p>
                      ) : null}
                      {row.status === "unknown" ? (
                        <p className="ws-muted">
                          This email may have gone. Sam is looking for it in your Sent folder and
                          will not send it again. The next email to this lead waits until then.
                        </p>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}

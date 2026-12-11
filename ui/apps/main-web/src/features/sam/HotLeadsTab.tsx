import { useCallback, useEffect, useState } from "react";

import { useToast } from "@connect/ui-web";

import { messageOf } from "../../lib/api";
import { useWorkspace } from "../../app/WorkspaceContext";
import {
  fetchHandoffs,
  saveSamSettings,
  updateHandoff,
  type Handoff,
  type SamOverview,
} from "./api";
import { Loading, when } from "./parts";

/** How each change to a hot lead reads in a toast, after the lead's name. */
const ACTION_TEXT: Record<string, { done: string; failed: string }> = {
  accept: { done: "is yours now", failed: "was not marked as accepted" },
  schedule: { done: "has a meeting set", failed: "did not get the meeting time" },
  won: { done: "is marked as won", failed: "was not marked as won" },
  lost: { done: "is marked as lost", failed: "was not marked as lost" },
  return: { done: "is back with Sam. Sam will carry on with this lead", failed: "was not sent back to Sam" },
};

const statusText: Record<Handoff["status"], string> = {
  new: "New",
  accepted: "Accepted",
  scheduled: "Meeting set",
  won: "Won",
  lost: "Lost",
  returned: "Sent back to Sam",
};

const statusTone = {
  new: "accent",
  accepted: "accent",
  scheduled: "good",
  won: "good",
  lost: "quiet",
  returned: "quiet",
} as const;

const reasonText: Record<string, string> = {
  interested: "Replied with interest",
  call_request: "Asked for a call",
  question: "Asked a question",
  booking_click: "Clicked your booking link",
  not_now: "Replied",
  other: "Replied",
};

const rules: { key: string; label: string; detail: string }[] = [
  { key: "interested", label: "Replies with interest", detail: "Yes, tell me more, sounds good" },
  { key: "call_request", label: "Asks for a call or meeting", detail: "Can we talk on Thursday?" },
  { key: "question", label: "Asks a question", detail: "How does it work? What does it cost?" },
  { key: "booking_click", label: "Clicks your booking link", detail: "They are looking at your calendar" },
  {
    key: "any_reply",
    label: "Any reply from a person",
    detail: "Everything except no thanks, unsubscribe, wrong person and automatic replies",
  },
];

const hoursSince = (iso: string) => Math.floor((Date.now() - new Date(iso).getTime()) / 3_600_000);

function HotSettings({ sam, onSaved }: { sam: SamOverview; onSaved: (next: SamOverview) => void }) {
  const { tenant } = useWorkspace();
  const settings = sam.settings;
  const [chosen, setChosen] = useState<string[]>(settings?.hot_on ?? []);
  const [alerts, setAlerts] = useState((settings?.notify_emails ?? []).join(", "));
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const [open, setOpen] = useState(!(settings?.notify_emails?.length ?? 0));
  if (!settings) return null;

  const save = async () => {
    setBusy(true);
    try {
      onSaved(
        await saveSamSettings(tenant.id, {
          ...settings,
          hot_on: chosen,
          notify_emails: alerts.split(/[,;\s]+/).filter(Boolean),
        }),
      );
      toast.success("Hot lead settings saved.");
    } catch (caught) {
      toast.error(`Hot lead settings were not saved. ${messageOf(caught)}`, {
        label: "Try again",
        run: () => void save(),
      });
    } finally {
      setBusy(false);
    }
  };

  return (
    <details className="ad-card ad-card-pad sam-card sam-guide" open={open} onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>What makes a lead hot, and who is told</summary>
      <p className="ws-muted">
        When a lead turns hot, Sam stops emailing them and Connect Answer emails the people below
        at once, from our own address. If nobody replies to the lead within a day, they get one
        reminder.
      </p>
      <fieldset className="sam-rules">
        <legend>A lead is hot when they...</legend>
        {rules.map((rule) => (
          <label key={rule.key} className="sam-switch">
            <input
              type="checkbox"
              checked={chosen.includes(rule.key)}
              disabled={!sam.can_manage}
              onChange={(event) =>
                setChosen((existing) =>
                  event.target.checked
                    ? [...existing, rule.key]
                    : existing.filter((item) => item !== rule.key),
                )
              }
            />
            <span>
              <strong>{rule.label}</strong>
              <span className="ws-muted"> {rule.detail}</span>
            </span>
          </label>
        ))}
      </fieldset>
      <div className="ws-field">
        <label htmlFor="hot-alerts">Email these people when a lead turns hot (up to 5)</label>
        <input
          id="hot-alerts"
          placeholder="you@example.com, sales@example.com"
          value={alerts}
          disabled={!sam.can_manage}
          onChange={(event) => setAlerts(event.target.value)}
        />
        <p className="ws-hint">Leave it empty to only see hot leads here. Text messages are coming later.</p>
      </div>
      {sam.can_manage ? (
        <button type="button" className="button" disabled={busy} onClick={() => void save()}>
          {busy ? "Saving..." : "Save"}
        </button>
      ) : null}
    </details>
  );
}

/** `datetime-local` gives "2026-11-20T14:30" in the person's own time. */
const toIso = (local: string) => new Date(local).toISOString();

function Card({
  hot,
  busy,
  act,
}: {
  hot: Handoff;
  busy: boolean;
  act: (action: string, meeting?: string) => Promise<void>;
}) {
  const [picking, setPicking] = useState(false);
  const [time, setTime] = useState("");
  const closed = hot.status === "won" || hot.status === "lost" || hot.status === "returned";

  return (
    <article className="sam-hot">
      <div className="sam-row-head">
        <h3>
          {hot.lead_name || hot.lead_email}
          {hot.company ? <span className="ws-muted"> · {hot.company}</span> : null}
        </h3>
        <span className="ws-chip" data-tone={statusTone[hot.status]}>
          {statusText[hot.status]}
        </span>
      </div>
      <p className="ws-muted">
        {hot.lead_email} · {reasonText[hot.reason] ?? "Replied"} · {when(hot.created_at)}
      </p>
      <p className="sam-hot-state">
        {hot.team_replied_at ? (
          <span className="ws-chip" data-tone="good">Your team replied {when(hot.team_replied_at)}</span>
        ) : closed ? null : (
          <span className="ws-chip" data-tone="accent">
            Waiting for your reply{hoursSince(hot.created_at) >= 1 ? ` for ${hoursSince(hot.created_at)} hours` : ""}
          </span>
        )}
        {hot.notified_at ? <span className="ws-muted"> Alert emailed {when(hot.notified_at)}.</span> : null}
        {hot.reminded_at ? <span className="ws-muted"> Reminder sent {when(hot.reminded_at)}.</span> : null}
      </p>
      <p>
        <strong>What they said:</strong> {hot.what_they_said || "Logged by hand."}
      </p>
      {hot.summary ? (
        <div className="sam-summary" aria-label="Sam's summary">
          <p>
            <strong>Sam&apos;s summary:</strong> {hot.summary.said}
          </p>
          {hot.summary.quotes.length ? (
            <ul className="ws-list">
              {hot.summary.quotes.map((line) => (
                <li key={line}>&ldquo;{line}&rdquo;</li>
              ))}
            </ul>
          ) : null}
          {hot.summary.next_step ? (
            <p>
              <strong>Suggested next step:</strong> {hot.summary.next_step}
            </p>
          ) : null}
        </div>
      ) : null}
      {hot.meeting_at ? (
        <p>
          <strong>Meeting:</strong> {when(hot.meeting_at)}
        </p>
      ) : null}
      {!closed ? (
        <div className="ws-actions">
          {hot.status === "new" ? (
            <button
              type="button"
              className="button"
              disabled={busy}
              onClick={() => void act("accept")}
            >
              Accept
            </button>
          ) : null}
          <button
            type="button"
            className="button button-secondary"
            disabled={busy}
            onClick={() => setPicking(!picking)}
          >
            Set meeting time
          </button>
          <button type="button" className="ws-link" disabled={busy} onClick={() => void act("won")}>
            Mark won
          </button>
          <button type="button" className="ws-link" disabled={busy} onClick={() => void act("lost")}>
            Mark lost
          </button>
          <button
            type="button"
            className="ws-link"
            disabled={busy}
            onClick={() => void act("return")}
          >
            Send back to Sam
          </button>
        </div>
      ) : null}
      {picking ? (
        <div className="sam-confirm">
          <div className="ws-field">
            <label htmlFor={`meet-${hot.id}`}>Meeting time</label>
            <input
              id={`meet-${hot.id}`}
              type="datetime-local"
              value={time}
              onChange={(event) => setTime(event.target.value)}
            />
          </div>
          <div className="ws-actions">
            <button
              type="button"
              className="button"
              disabled={busy || !time}
              onClick={() => {
                void act("schedule", toIso(time));
                setPicking(false);
              }}
            >
              Save
            </button>
            <button type="button" className="ws-link" onClick={() => setPicking(false)}>
              Cancel
            </button>
          </div>
        </div>
      ) : null}
    </article>
  );
}

export function HotLeadsTab({
  onChanged,
  sam,
  onSaved,
}: {
  onChanged: () => void;
  sam: SamOverview;
  onSaved: (next: SamOverview) => void;
}) {
  const { tenant } = useWorkspace();
  const [items, setItems] = useState<Handoff[] | null>(null);
  const [showReturned, setShowReturned] = useState(false);
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState("");
  const toast = useToast();

  const load = useCallback(async () => {
    setItems((await fetchHandoffs(tenant.id, showReturned)).items);
    setLoadError("");
  }, [tenant.id, showReturned]);

  const firstLoad = useCallback(() => {
    setLoadError("");
    load().catch((caught: unknown) => setLoadError(messageOf(caught)));
  }, [load]);

  useEffect(() => {
    load().catch((caught: unknown) => setLoadError(messageOf(caught)));
  }, [load]);

  const act = async (hot: Handoff, action: string, meeting?: string) => {
    const who = hot.lead_name || hot.lead_email;
    const outcome = ACTION_TEXT[action] ?? { done: "saved", failed: "was not saved" };
    setBusy(true);
    try {
      await updateHandoff(tenant.id, hot.id, action, meeting);
    } catch (caught) {
      toast.error(`${who} ${outcome.failed}. ${messageOf(caught)}`, {
        label: "Try again",
        run: () => void act(hot, action, meeting),
      });
      return;
    } finally {
      setBusy(false);
    }
    toast.success(`${who} ${outcome.done}.`);
    onChanged();
    load().catch((caught: unknown) =>
      toast.error(`The hot leads didn't refresh. ${messageOf(caught)}`, { label: "Try again", run: firstLoad }),
    );
  };

  if (!items) return <Loading what="Your hot leads" error={loadError} onRetry={firstLoad} />;

  return (
    <>
    <HotSettings sam={sam} onSaved={onSaved} />
    <section className="ad-card ad-card-pad sam-card" aria-labelledby="hot-title">
      <div className="sam-list-head">
        <h2 id="hot-title">Hot leads</h2>
        <label className="sam-switch">
          <input
            type="checkbox"
            checked={showReturned}
            onChange={(event) => setShowReturned(event.target.checked)}
          />
          Show sent back
        </label>
      </div>
      <p className="ws-muted">
        People ready to talk. Sam has stopped emailing them so your team can take over. Reply
        from your own mailbox: Sam sees your reply and marks the lead as answered.
      </p>
      {items.length === 0 ? (
        <p className="ws-muted">No hot leads yet. They show up here when someone replies with interest.</p>
      ) : (
        <div className="sam-hots">
          {items.map((hot) => (
            <Card
              key={`${hot.id}-${hot.status}`}
              hot={hot}
              busy={busy}
              act={(action, meeting) => act(hot, action, meeting)}
            />
          ))}
        </div>
      )}
    </section>
    </>
  );
}

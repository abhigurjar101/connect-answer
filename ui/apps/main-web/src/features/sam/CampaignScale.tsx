import { useCallback, useEffect, useState } from "react";

import { useToast } from "@connect/ui-web";
import { messageOf } from "../../lib/api";
import { useWorkspace } from "../../app/WorkspaceContext";
import type { Campaign, CampaignStep } from "./campaignsApi";
import {
  addVariant,
  chooseVariant,
  fetchExperiments,
  fetchMailboxes,
  removeVariant,
  setCampaignMailbox,
  type Experiments,
  type MailboxItem,
} from "./scaleApi";

/** Which mailbox a campaign sends from. The main one unless the client picks another. */
export function CampaignMailbox({
  campaign,
  canChange,
  onChanged,
}: {
  campaign: Campaign;
  canChange: boolean;
  onChanged: () => void;
}) {
  const { tenant } = useWorkspace();
  const toast = useToast();
  const [items, setItems] = useState<MailboxItem[]>([]);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let current = true;
    fetchMailboxes(tenant.id)
      .then((found) => {
        if (current) setItems(found.items);
      })
      .catch(() => undefined);
    return () => {
      current = false;
    };
  }, [tenant.id]);

  // Only one mailbox: nothing to choose.
  if (items.length < 2) return null;
  const chosen = campaign.mailbox ?? "";
  const label = (item: MailboxItem) =>
    `${item.label}${item.connection.address ? ` (${item.connection.address})` : " (not connected)"}`;

  const change = async (value: string) => {
    setBusy(true);
    try {
      await setCampaignMailbox(tenant.id, campaign.id, value);
      toast.success("The campaign sends from that mailbox now.");
      onChanged();
    } catch (caught) {
      toast.error(`The mailbox was not changed. ${messageOf(caught)}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="ws-field">
      <label htmlFor="camp-mailbox">Sends from</label>
      <select
        id="camp-mailbox"
        className="ws-select"
        value={chosen}
        disabled={!canChange || busy}
        onChange={(event) => void change(event.target.value)}
      >
        {items.map((item) => (
          <option key={item.id || "main"} value={item.id}>
            {label(item)}
          </option>
        ))}
      </select>
    </div>
  );
}

/** Version B of an email, and how each version did once both reached the minimum. Sam never
 *  picks a winner: the client keeps one. */
export function ExperimentsCard({
  campaign,
  steps,
  canChange,
  onChanged,
}: {
  campaign: Campaign;
  steps: CampaignStep[];
  canChange: boolean;
  onChanged: () => void;
}) {
  const { tenant } = useWorkspace();
  const toast = useToast();
  const [found, setFound] = useState<Experiments | null>(null);
  const [position, setPosition] = useState(steps[0]?.position ?? 1);
  const [kind, setKind] = useState<"subject" | "opening">("subject");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);

  const load = useCallback(() => {
    fetchExperiments(tenant.id, campaign.id)
      .then(setFound)
      .catch(() => undefined);
  }, [tenant.id, campaign.id]);

  useEffect(() => {
    load();
  }, [load]);

  const act = async (work: () => Promise<Experiments>, done: string) => {
    setBusy(true);
    try {
      setFound(await work());
      toast.success(done);
      onChanged();
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  if (!found) return null;
  const stopped = campaign.state === "draft" || campaign.state === "approved" || campaign.state === "paused";
  const free = steps.filter((step) => !found.items.some((item) => item.position === step.position));

  return (
    <div className="sam-experiments" aria-label="Experiments">
      <h4>Experiments</h4>
      <p className="ws-muted">
        Try another subject or opening on one email. Half the people get each version, the same half every time.
        Results show once each version has gone to {found.min_sends} people; you choose which to keep.
      </p>
      {found.items.map((item) => (
        <div key={item.position} className="sam-confirm">
          <p>
            <strong>Email {item.position}</strong>, version B {item.kind === "subject" ? "subject" : "opening"}:{" "}
            <em>{item.kind === "subject" ? item.variant_subject : item.variant_body.split("\n\n")[1] ?? item.variant_body}</em>
          </p>
          <p>{item.note}</p>
          {item.ready ? (
            <table className="ws-table" aria-label={`Experiment on email ${item.position}`}>
              <thead>
                <tr>
                  <th scope="col">Version</th>
                  <th scope="col">Sent</th>
                  <th scope="col">Replies</th>
                  <th scope="col">Positive</th>
                  <th scope="col">Meetings</th>
                </tr>
              </thead>
              <tbody>
                {[item.a, item.b].map((arm) => (
                  <tr key={arm.arm}>
                    <td>{arm.arm}</td>
                    <td>{arm.sends}</td>
                    <td>
                      {arm.replies} ({arm.reply_rate ?? 0}%)
                    </td>
                    <td>{arm.positive}</td>
                    <td>{arm.meetings}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : null}
          {canChange ? (
            <div className="ws-actions">
              <button
                type="button"
                className="button button-secondary"
                disabled={busy}
                onClick={() =>
                  void act(() => chooseVariant(tenant.id, campaign.id, item.position, "A"), "Version A kept.")
                }
              >
                Keep version A
              </button>
              <button
                type="button"
                className="button button-secondary"
                disabled={busy}
                onClick={() =>
                  void act(
                    () => chooseVariant(tenant.id, campaign.id, item.position, "B"),
                    "Version B kept. Everyone gets it from now on.",
                  )
                }
              >
                Keep version B
              </button>
              {stopped ? (
                <button
                  type="button"
                  className="ws-link"
                  disabled={busy}
                  onClick={() =>
                    void act(() => removeVariant(tenant.id, campaign.id, item.position), "The experiment is stopped.")
                  }
                >
                  Stop the experiment
                </button>
              ) : null}
            </div>
          ) : null}
        </div>
      ))}
      {canChange && stopped && free.length ? (
        open ? (
          <form
            className="sam-confirm"
            onSubmit={(event) => {
              event.preventDefault();
              void act(async () => {
                const next = await addVariant(tenant.id, campaign.id, position, { kind, text });
                setText("");
                setOpen(false);
                return next;
              }, "Version B added. Approve the Message checkpoint again.");
            }}
          >
            <div className="ws-field">
              <label htmlFor="exp-step">Email</label>
              <select
                id="exp-step"
                className="ws-select"
                value={position}
                onChange={(event) => setPosition(Number(event.target.value))}
              >
                {free.map((step) => (
                  <option key={step.position} value={step.position}>
                    Email {step.position}: {step.subject}
                  </option>
                ))}
              </select>
            </div>
            <div className="ws-field">
              <label htmlFor="exp-kind">Change</label>
              <select
                id="exp-kind"
                className="ws-select"
                value={kind}
                onChange={(event) => setKind(event.target.value === "opening" ? "opening" : "subject")}
              >
                <option value="subject">The subject</option>
                <option value="opening">The opening paragraph</option>
              </select>
            </div>
            <div className="ws-field">
              <label htmlFor="exp-text">Version B&apos;s {kind === "subject" ? "subject" : "opening"}</label>
              <textarea
                id="exp-text"
                className="ws-input"
                rows={kind === "subject" ? 1 : 4}
                value={text}
                onChange={(event) => setText(event.target.value)}
              />
            </div>
            <div className="ws-actions">
              <button type="submit" className="button" disabled={busy || !text.trim()}>
                Add version B
              </button>
              <button type="button" className="ws-link" onClick={() => setOpen(false)}>
                Cancel
              </button>
            </div>
          </form>
        ) : (
          <button type="button" className="button button-secondary" onClick={() => setOpen(true)}>
            Try a version B
          </button>
        )
      ) : null}
      {canChange && !stopped && !found.items.length ? (
        <p className="ws-muted">Pause the campaign to add a version B.</p>
      ) : null}
    </div>
  );
}

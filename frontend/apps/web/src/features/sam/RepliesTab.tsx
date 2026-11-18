import { useCallback, useEffect, useState } from "react";

import { messageOf } from "../auth/api";
import { useWorkspace } from "../workspace/WorkspaceContext";
import { checkReplies, fetchMailbox, fetchReplies, type ReplyItem } from "./api";
import { Notice, Problem, when } from "./parts";

export const kindLabel: Record<string, string> = {
  interested: "Interested",
  call_request: "Asked for a call",
  question: "Question",
  not_now: "Not now",
  not_interested: "Not interested",
  wrong_person: "Wrong person",
  opt_out: "Asked to stop",
  complaint: "Complaint",
  out_of_office: "Out of office",
  auto_reply: "Automatic reply",
  bounce: "Bad address",
  other: "Other",
};

const tone = (kind: string) =>
  kind === "interested" || kind === "call_request"
    ? "good"
    : kind === "opt_out" || kind === "complaint" || kind === "bounce"
      ? "accent"
      : "quiet";

export function RepliesTab({
  canManage,
  go,
  onChanged,
}: {
  canManage: boolean;
  go: (tab: "mailbox") => void;
  onChanged: () => void;
}) {
  const { tenant } = useWorkspace();
  const [items, setItems] = useState<ReplyItem[] | null>(null);
  const [kind, setKind] = useState("");
  const [canRead, setCanRead] = useState(true);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const [list, mailbox] = await Promise.all([
        fetchReplies(tenant.id, kind),
        fetchMailbox(tenant.id),
      ]);
      setItems(list.items);
      setCanRead(mailbox.can_read);
    } catch (caught) {
      setError(messageOf(caught));
    }
  }, [tenant.id, kind]);

  useEffect(() => {
    void load();
  }, [load]);

  const check = async () => {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const result = await checkReplies(tenant.id);
      setMessage(
        result.reason
          ? result.reason
          : result.found === 0
            ? "No new replies."
            : `${result.found} new ${result.found === 1 ? "reply" : "replies"}.`,
      );
      await load();
      onChanged();
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  if (!items) return <Problem text={error} />;

  return (
    <>
      {message ? <Notice>{message}</Notice> : null}
      <Problem text={error} />
      {!canRead ? (
        <p className="ws-banner" role="status">
          <strong>Sam cannot see replies yet.</strong> Sign in to your mailbox again on the{" "}
          <button type="button" className="ws-link" onClick={() => go("mailbox")}>
            Mailbox
          </button>{" "}
          tab and approve reading replies. Until then, anyone who answers will still get the
          next follow-up.
        </p>
      ) : null}
      <section className="ad-card ad-card-pad sam-card" aria-labelledby="replies-title">
        <div className="sam-list-head">
          <h2 id="replies-title">Replies</h2>
          <div className="ws-actions">
            <select
              aria-label="Show"
              value={kind}
              onChange={(event) => setKind(event.target.value)}
            >
              <option value="">All replies</option>
              {Object.entries(kindLabel).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
            {canManage ? (
              <button
                type="button"
                className="button button-secondary"
                disabled={busy || !canRead}
                onClick={() => void check()}
              >
                {busy ? "Checking..." : "Check now"}
              </button>
            ) : null}
          </div>
        </div>
        <p className="ws-muted">
          Sam looks for replies every few minutes. Anyone who answers, except an automatic
          reply, stops getting emails. Only a short preview is kept, never the whole message.
        </p>
        {items.length === 0 ? (
          <p className="ws-muted">No replies yet.</p>
        ) : (
          <div className="ws-table-wrap">
            <table className="ws-table">
              <thead>
                <tr>
                  <th scope="col">When</th>
                  <th scope="col">From</th>
                  <th scope="col">What it means</th>
                  <th scope="col">Preview</th>
                </tr>
              </thead>
              <tbody>
                {items.map((row) => (
                  <tr key={row.id}>
                    <td>{when(row.received_at)}</td>
                    <td>
                      {row.lead_name || row.lead_email}
                      {row.lead_name ? <p className="ws-muted">{row.lead_email}</p> : null}
                    </td>
                    <td>
                      <span className="ws-chip" data-tone={tone(row.kind)}>
                        {kindLabel[row.kind] ?? row.kind}
                      </span>
                      {row.by_hand ? (
                        <span className="ws-chip" data-tone="quiet">
                          Logged by hand
                        </span>
                      ) : null}
                    </td>
                    <td>{row.snippet || row.subject}</td>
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

import { useCallback, useEffect, useState } from "react";

import { useToast } from "@connect/ui-web";

import { messageOf } from "../../lib/api";
import { useWorkspace } from "../../app/WorkspaceContext";
import { checkReplies, fetchMailbox, fetchReplies, type ReplyItem } from "./api";
import { ReadingCell, RepliesNeedingYou } from "./Conversations";
import { fetchReviews, type ReplyReview } from "./conversationsApi";
import { Loading, when } from "./parts";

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

/** What a check found, in words. */
export function checkText(found: number, test: number): string {
  if (found === 0) return "No new replies.";
  const real = found - test;
  const replies = (count: number) => `${count} new ${count === 1 ? "reply" : "replies"}`;
  if (test === 0) return `${replies(found)}.`;
  const toTests = `${test === 1 ? "1 reply" : `${test} replies`} to a test email`;
  if (real === 0) return `${toTests}. It is marked Test and changes nothing about the lead.`;
  return `${replies(real)}, and ${toTests}.`;
}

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
  const [loadError, setLoadError] = useState("");
  // What Sam made of each reply (campaign clients only). Shown when it loads; the replies
  // themselves never wait for it.
  const [reviews, setReviews] = useState<ReplyReview[]>([]);
  const toast = useToast();

  const load = useCallback(async () => {
    const [list, mailbox, read] = await Promise.all([
      fetchReplies(tenant.id, kind),
      fetchMailbox(tenant.id),
      fetchReviews(tenant.id).catch(() => ({ items: [] as ReplyReview[] })),
    ]);
    setItems(list.items);
    setCanRead(mailbox.can_read);
    setReviews(read.items);
  }, [tenant.id, kind]);

  const changed = (review: ReplyReview) =>
    setReviews((current) => current.map((item) => (item.id === review.id ? review : item)));
  const byReply = new Map(reviews.map((item) => [item.reply_id, item]));
  const open = reviews.filter((item) => item.state === "waiting" || item.state === "needs_you");

  const retryLoad = useCallback(() => {
    setLoadError("");
    load().catch((caught: unknown) => setLoadError(messageOf(caught)));
  }, [load]);

  useEffect(() => {
    load().catch((caught: unknown) => setLoadError(messageOf(caught)));
  }, [load]);

  const check = async () => {
    setBusy(true);
    try {
      const result = await checkReplies(tenant.id);
      if (result.reason && result.problem !== false) toast.error(result.reason);
      else if (result.reason) toast.success(result.reason);
      else toast.success(checkText(result.found, result.test ?? 0));
    } catch (caught) {
      toast.error(`Sam couldn't check for replies. ${messageOf(caught)}`, { label: "Try again", run: () => void check() });
      return;
    } finally {
      setBusy(false);
    }
    onChanged();
    load().catch((caught: unknown) =>
      toast.error(`The replies didn't refresh. ${messageOf(caught)}`, { label: "Try again", run: retryLoad }),
    );
  };

  if (!items) return <Loading what="The replies" error={loadError} onRetry={retryLoad} />;

  return (
    <>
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
      <RepliesNeedingYou items={open} canManage={canManage} onChanged={changed} />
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
          Replies to test emails show here marked Test; they never stop a lead or make it hot.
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
                      {row.is_test ? (
                        <span className="ws-chip" data-tone="quiet" title="A reply to a test email. It changes nothing about the lead.">
                          Test
                        </span>
                      ) : null}
                      <ReadingCell review={byReply.get(row.id)} canManage={canManage} onChecked={changed} />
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

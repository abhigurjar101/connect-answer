import { useCallback, useEffect, useState } from "react";

import { useToast } from "@connect/ui-web";

import { messageOf } from "../../lib/api";
import { useWorkspace } from "../../app/WorkspaceContext";
import {
  approveReview,
  checkReview,
  dismissReview,
  fetchAutonomy,
  fetchCampaignReport,
  setAutonomy,
  sure,
  type Autonomy,
  type CampaignReport,
  type ReplyReview,
} from "./conversationsApi";
import { Loading, Notice } from "./parts";

export const samKinds: Record<string, string> = {
  interested: "Interested",
  question: "Question",
  referral: "Referral",
  not_now: "Not now",
  not_interested: "Not interested",
  unsubscribe: "Asked to stop",
  out_of_office: "Out of office",
  wrong_person: "Wrong person",
  bounce: "Bad address",
  complaint: "Complaint",
  other: "Other",
};

const levelText: Record<string, string> = {
  shadow: "Shadow",
  suggest: "Suggest",
  automatic: "Automatic",
};

const levelHelp: Record<string, string> = {
  shadow: "Sam reads and drafts quietly. Your team works as usual.",
  suggest: "Sam drafts an answer. A person approves it before it is sent.",
  automatic: "Sam sends a fixed, approved answer by itself.",
};

const stateText: Record<ReplyReview["state"], string> = {
  shadow: "Shadow: nothing sent",
  waiting: "Waiting for your approval",
  needs_you: "Needs you",
  sent: "Answer sent",
  done: "Done",
  dismissed: "Dismissed",
};

/** Sam's reading of one reply, as a chip: kind and how sure. */
export function SamReading({ review }: { review: ReplyReview }) {
  if (review.source !== "ai") {
    return (
      <span className="ws-chip" data-tone="quiet" title="Sam's AI did not read this reply. Today's rules decided.">
        Rules only
      </span>
    );
  }
  return (
    <span
      className="ws-chip"
      data-tone={review.confidence < 0.7 ? "accent" : "quiet"}
      title={review.summary || undefined}
    >
      Sam: {review.kind_label} · {sure(review.confidence)}
    </span>
  );
}

/** "Was Sam right?" for a reply in Shadow: the check the agreement numbers count. */
export function CheckReading({ review, onChecked }: { review: ReplyReview; onChecked: (review: ReplyReview) => void }) {
  const { tenant } = useWorkspace();
  const toast = useToast();
  if (review.source !== "ai") return null;
  if (review.person_kind) {
    return (
      <span className="ws-muted">
        {review.agreed ? "You agreed." : `You said: ${samKinds[review.person_kind] ?? review.person_kind}.`}
      </span>
    );
  }
  return (
    <select
      aria-label={`What this reply really was (Sam said ${review.kind_label})`}
      value=""
      onChange={(event) => {
        const kind = event.target.value;
        if (!kind) return;
        checkReview(tenant.id, review.id, kind)
          .then((saved) => {
            onChecked(saved);
            toast.success(saved.agreed ? "Noted: Sam was right." : "Noted: Sam will learn from this.");
          })
          .catch((caught: unknown) => toast.error(messageOf(caught)));
      }}
    >
      <option value="">Was Sam right?</option>
      <option value={review.kind}>Yes, {review.kind_label.toLowerCase()}</option>
      {Object.entries(samKinds)
        .filter(([key]) => key !== review.kind)
        .map(([key, label]) => (
          <option key={key} value={key}>
            No, {label.toLowerCase()}
          </option>
        ))}
    </select>
  );
}

/** Sam's reading in the Replies table, and the check for a reply in Shadow. */
export function ReadingCell({
  review,
  canManage,
  onChecked,
}: {
  review: ReplyReview | undefined;
  canManage: boolean;
  onChecked: (review: ReplyReview) => void;
}) {
  if (!review) return null;
  return (
    <div>
      <SamReading review={review} />
      {review.state === "sent" ? <span className="ws-muted"> Answer sent.</span> : null}
      {canManage ? <CheckReading review={review} onChecked={onChecked} /> : null}
    </div>
  );
}

/** One reply that waits for a person: what Sam read, the lines that show it, and its
 *  draft answer to approve (as it is, or edited), or dismiss. */
function NeedsYouCard({
  review,
  canManage,
  onDone,
}: {
  review: ReplyReview;
  canManage: boolean;
  onDone: (review: ReplyReview) => void;
}) {
  const { tenant } = useWorkspace();
  const toast = useToast();
  const [body, setBody] = useState(review.draft_body);
  const [busy, setBusy] = useState(false);
  const who = review.lead_name || review.lead_email;

  const approve = async () => {
    setBusy(true);
    try {
      const saved = await approveReview(tenant.id, review.id, body === review.draft_body ? undefined : body);
      toast.success(saved.state === "sent" ? `Answer sent to ${who}, in the same conversation.` : "Done.");
      onDone(saved);
    } catch (caught) {
      toast.error(`Nothing was sent. ${messageOf(caught)}`);
    } finally {
      setBusy(false);
    }
  };

  const dismiss = async (kind?: string) => {
    setBusy(true);
    try {
      onDone(await dismissReview(tenant.id, review.id, kind));
      toast.success("Dismissed. Nothing was sent.");
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className="sam-needs" aria-label={`Reply from ${who}`}>
      <p>
        <strong>{who}</strong>
        {review.company ? ` (${review.company})` : ""} <SamReading review={review} />{" "}
        <span className="ws-chip" data-tone="accent">
          {stateText[review.state]}
        </span>
      </p>
      {review.why ? <p className="ws-muted">{review.why}</p> : null}
      <p>
        <strong>They wrote:</strong> {review.snippet || review.subject}
      </p>
      {review.evidence.length ? (
        <ul className="ws-list" aria-label="Lines that show it">
          {review.evidence.map((line) => (
            <li key={line}>&ldquo;{line}&rdquo;</li>
          ))}
        </ul>
      ) : null}
      {review.return_on ? <p className="ws-muted">Back or try again on {review.return_on}.</p> : null}
      {review.referral_email ? (
        <p className="ws-muted">
          They named {review.referral_name || review.referral_email} ({review.referral_email}). Sam adds them held,
          for you to approve.
        </p>
      ) : null}
      {review.draft_body || review.state === "waiting" ? (
        <div className="ws-field">
          <label htmlFor={`sam-draft-${review.id}`}>
            Sam&apos;s answer{review.draft_subject ? ` (${review.draft_subject})` : ""}
          </label>
          <textarea
            id={`sam-draft-${review.id}`}
            rows={5}
            value={body}
            disabled={!canManage || busy}
            onChange={(event) => setBody(event.target.value)}
          />
          <p className="ws-muted">Written from your Brain only. It goes as a reply in the same conversation.</p>
        </div>
      ) : null}
      {canManage ? (
        <div className="ws-actions">
          {review.state === "waiting" ? (
            <button type="button" className="button" disabled={busy} onClick={() => void approve()}>
              {body.trim() ? "Approve and send" : "Approve"}
            </button>
          ) : null}
          <button type="button" className="button button-secondary" disabled={busy} onClick={() => void dismiss()}>
            Dismiss
          </button>
          <select
            aria-label="Sam got it wrong: it was"
            value=""
            disabled={busy}
            onChange={(event) => {
              if (event.target.value) void dismiss(event.target.value);
            }}
          >
            <option value="">Sam got it wrong...</option>
            {Object.entries(samKinds)
              .filter(([key]) => key !== review.kind)
              .map(([key, label]) => (
                <option key={key} value={key}>
                  It was: {label.toLowerCase()}
                </option>
              ))}
          </select>
        </div>
      ) : null}
    </li>
  );
}

/** "Replies needing you": low-confidence readings, complaints, and answers waiting for
 *  approval. */
export function RepliesNeedingYou({
  items,
  canManage,
  onChanged,
}: {
  items: ReplyReview[];
  canManage: boolean;
  onChanged: (review: ReplyReview) => void;
}) {
  if (!items.length) return null;
  return (
    <section className="ad-card ad-card-pad sam-card" aria-labelledby="sam-needs-title">
      <h2 id="sam-needs-title">Replies needing you</h2>
      <p className="ws-muted">
        Sam was not sure about these, or has an answer ready for you to approve. Nothing is sent until you
        approve it.
      </p>
      <ul className="sam-plan">
        {items.map((review) => (
          <NeedsYouCard key={review.id} review={review} canManage={canManage} onDone={onChanged} />
        ))}
      </ul>
    </section>
  );
}

/** Sam's autonomy: per reply kind, the level, how often Sam agreed with your team, and the
 *  switch, which only moves up once the numbers allow it. */
export function AutonomyPanel({ canManage }: { canManage: boolean }) {
  const { tenant } = useWorkspace();
  const toast = useToast();
  const [autonomy, setFound] = useState<Autonomy | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");

  const load = useCallback(async () => setFound(await fetchAutonomy(tenant.id)), [tenant.id]);
  const retry = useCallback(() => {
    setError("");
    load().catch((caught: unknown) => setError(messageOf(caught)));
  }, [load]);
  useEffect(() => {
    load().catch((caught: unknown) => setError(messageOf(caught)));
  }, [load]);

  const change = async (kind: string, level: string) => {
    setBusy(kind);
    try {
      setFound(await setAutonomy(tenant.id, kind, level));
      toast.success(`${samKinds[kind] ?? kind} replies: ${levelText[level] ?? level}.`);
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy("");
    }
  };

  return (
    <section className="ad-card ad-card-pad sam-card" aria-labelledby="sam-autonomy-title">
      <h2 id="sam-autonomy-title">Sam&apos;s autonomy</h2>
      {!autonomy ? (
        <Loading what="Sam's autonomy" error={error} onRetry={retry} />
      ) : (
        <>
          <p className="ws-muted">
            Every kind of reply starts in Shadow. {autonomy.rule} {autonomy.never}
          </p>
          <table className="ws-table">
            <thead>
              <tr>
                <th scope="col">Reply</th>
                <th scope="col">Now</th>
                <th scope="col">Agreement</th>
                <th scope="col">Change</th>
              </tr>
            </thead>
            <tbody>
              {autonomy.rows.map((row) => {
                const levels = row.highest === "automatic" ? ["shadow", "suggest", "automatic"] : ["shadow", "suggest"];
                return (
                  <tr key={row.kind}>
                    <td>{row.label}</td>
                    <td>
                      <span className="ws-chip" data-tone={row.level === "shadow" ? "quiet" : "good"} title={levelHelp[row.level]}>
                        {row.level_label}
                      </span>
                    </td>
                    <td>
                      {row.compared ? `${row.percent ?? 0}% (${row.agreed} of ${row.compared})` : "Not checked yet"}
                    </td>
                    <td>
                      {row.kind === "complaint" || row.kind === "bounce" ? (
                        <span className="ws-muted">{row.blocked}</span>
                      ) : (
                        <>
                          <select
                            aria-label={`Level for ${row.label} replies`}
                            value={row.level}
                            disabled={!canManage || busy === row.kind}
                            onChange={(event) => void change(row.kind, event.target.value)}
                          >
                            {levels.map((level) => (
                              <option
                                key={level}
                                value={level}
                                disabled={level === row.next_level && Boolean(row.blocked)}
                              >
                                {levelText[level]}
                              </option>
                            ))}
                          </select>
                          {row.next_level && row.blocked ? (
                            <p className="ws-muted">
                              {levelText[row.next_level]} not yet: {row.blocked}
                            </p>
                          ) : null}
                        </>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {!canManage ? <p className="ws-muted">Only an owner or administrator can change these.</p> : null}
        </>
      )}
    </section>
  );
}

/** A campaign's results per email, and plain notes with how much they rest on. */
export function WhatWeNoticed({ campaignId }: { campaignId: string }) {
  const { tenant } = useWorkspace();
  const [report, setReport] = useState<CampaignReport | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(async () => setReport(await fetchCampaignReport(tenant.id, campaignId)), [tenant.id, campaignId]);
  const retry = useCallback(() => {
    setError("");
    load().catch((caught: unknown) => setError(messageOf(caught)));
  }, [load]);
  useEffect(() => {
    load().catch((caught: unknown) => setError(messageOf(caught)));
  }, [load]);

  return (
    <section className="ad-card ad-card-pad sam-card" aria-labelledby="camp-noticed-title">
      <h3 id="camp-noticed-title">What we noticed</h3>
      {!report ? (
        <Loading what="The results" error={error} onRetry={retry} />
      ) : (
        <>
          {report.steps.length ? (
            <table className="ws-table">
              <thead>
                <tr>
                  <th scope="col">Email</th>
                  <th scope="col">Sent</th>
                  <th scope="col">Replies</th>
                  <th scope="col">Positive</th>
                  <th scope="col">Booking-link clicks</th>
                  <th scope="col">Opens (signal only)</th>
                </tr>
              </thead>
              <tbody>
                {report.steps.map((row) => (
                  <tr key={row.step}>
                    <td>Email {row.step}</td>
                    <td>{row.sent}</td>
                    <td>
                      {row.replies}
                      {row.reply_rate !== null ? ` (${row.reply_rate}%)` : ""}
                    </td>
                    <td>{row.positive}</td>
                    <td>{row.booking_clicks}</td>
                    <td>{row.opens}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : null}
          <ul className="ws-list">
            {report.notes.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
          {report.suggestions.length ? (
            <>
              <h4>Suggestions</h4>
              <p className="ws-muted">Recommendations only. Sam never changes a campaign by itself.</p>
              <ul className="ws-list">
                {report.suggestions.map((tip) => (
                  <li key={tip}>{tip}</li>
                ))}
              </ul>
            </>
          ) : null}
        </>
      )}
    </section>
  );
}

/** Sam's strategy behind an AI-assisted plan, in plain words. */
export function StrategyNote({ strategy }: { strategy: string }) {
  if (!strategy) return null;
  let plan: { summary?: string; success_measure?: string; steps?: number; delay_days?: number } = {};
  try {
    plan = JSON.parse(strategy) as typeof plan;
  } catch {
    return null;
  }
  return (
    <Notice>
      <strong>Sam&apos;s strategy:</strong> {plan.summary} {plan.steps ? `${plan.steps} emails each, ` : ""}
      {plan.delay_days ? `${plan.delay_days} business days apart. ` : ""}
      {plan.success_measure ? `Success: ${plan.success_measure}` : ""}
    </Notice>
  );
}

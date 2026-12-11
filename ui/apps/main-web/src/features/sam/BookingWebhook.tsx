import { useEffect, useState } from "react";

import { useToast } from "@connect/ui-web";
import { messageOf } from "../../lib/api";
import { useWorkspace } from "../../app/WorkspaceContext";
import { Notice, when } from "./parts";
import { fetchBookingHook, rotateBookingSecret, type BookingHook } from "./scaleApi";

const EXAMPLE = `{"event_id": "abc123", "invitee_email": "pat@example.com", "start_time": "2026-12-09T15:00:00Z"}`;

/** Confirmed meetings from your booking tool. A click on the booking link stays a click; a
 *  meeting counts only when the tool confirms it here, or someone marks it on the lead. */
export function BookingWebhookCard({ canManage }: { canManage: boolean }) {
  const { tenant } = useWorkspace();
  const toast = useToast();
  const [hook, setHook] = useState<BookingHook | null>(null);
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let current = true;
    fetchBookingHook(tenant.id)
      .then((found) => {
        if (current) setHook(found);
      })
      .catch(() => undefined);
    return () => {
      current = false;
    };
  }, [tenant.id]);

  if (!hook) return null;

  const rotate = async () => {
    setBusy(true);
    try {
      const next = await rotateBookingSecret(tenant.id);
      setHook(next);
      setSecret(next.secret);
      toast.success("New secret made. Copy it now: it is not shown again.");
    } catch (caught) {
      toast.error(`The secret was not made. ${messageOf(caught)}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="ad-card ad-card-pad sam-card" aria-labelledby="hook-title">
      <h2 id="hook-title">Booking events</h2>
      <p>
        Let your booking tool tell Sam when someone books a meeting. The meeting stops Sam&apos;s emails to that
        person and counts as a meeting in your reports. Clicks on your booking link stay clicks.
      </p>
      {!hook.available ? (
        <p className="ws-muted">Booking events are not switched on for this server yet.</p>
      ) : (
        <>
          <div className="ws-field">
            <label htmlFor="hook-url">Webhook address</label>
            <input id="hook-url" className="ws-input" readOnly value={hook.url} />
          </div>
          <p className="ws-muted">
            Send a POST with JSON like <code>{EXAMPLE}</code>, signed in the <code>{hook.signature_header}</code>{" "}
            header as <code>t=&lt;unix seconds&gt;,v1=&lt;HMAC-SHA256 of &quot;t.&quot; and the body&gt;</code>.
            Requests older than five minutes, or seen before, change nothing.
          </p>
          <p>
            {hook.configured
              ? `A secret is set${hook.rotated_at ? ` (made ${when(hook.rotated_at)})` : ""}.`
              : "No secret yet."}
          </p>
          {secret ? (
            <Notice>
              Your new secret: <code>{secret}</code>. Copy it into your booking tool now. Sam keeps it safely and
              never shows it again.
            </Notice>
          ) : null}
          {canManage ? (
            <button type="button" className="button button-secondary" disabled={busy} onClick={() => void rotate()}>
              {hook.configured ? "Make a new secret" : "Make the secret"}
            </button>
          ) : (
            <p className="ws-muted">Only an owner or administrator can set this up.</p>
          )}
        </>
      )}
    </section>
  );
}

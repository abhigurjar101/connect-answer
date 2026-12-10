import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Send } from "lucide-react";
import { useState } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchPosts, markRead, openPatientChat, writePost } from "../../../../features/chat/api";
import { fetchMessages, MESSAGE_STATUS, MESSAGE_CHANNELS } from "../../../../features/messaging/api";
import { APPOINTMENT_STATUS, fetchAppointments, type Appointment } from "../../../../features/scheduling/api";
import { messageOf } from "../../../../lib/api";
import { LoadState, TextArea, useClassicAccess, useClassicToast } from "../../../components";
import { mdyTime, words } from "../shared/format";
import "./buckets.css";

/**
 * The patient dashboard's live tabs and facts: the order's appointment, the patient's own
 * team channel ("My Team", team chat kept on the patient), and the messages sent to and
 * from the patient ("External", the messaging log).
 */

const OPEN = new Set(["requested", "booked", "confirmed", "en_route"]);

/** The next open appointment, else the latest one. */
export function chosenAppointment(rows: Appointment[]): Appointment | undefined {
  const sorted = [...rows].sort((a, b) => a.starts_at.localeCompare(b.starts_at));
  const now = new Date().toISOString();
  return sorted.find((row) => OPEN.has(row.status) && row.starts_at >= now) ?? sorted.find((row) => OPEN.has(row.status)) ?? sorted.at(-1);
}

/** The Summary's "Appointment": when it is and its status, or "--". */
export function OrderAppointment({ orderId }: { orderId: string }) {
  const { tenant } = useWorkspace();
  const found = useQuery({
    queryKey: ["classic", "po", "order-appointments", tenant.id, orderId],
    retry: false,
    queryFn: () => fetchAppointments(tenant.id, { order_id: orderId, limit: 50 }),
  });
  if (found.isPending) return <>…</>;
  if (found.error) return <span title={messageOf(found.error)}>--</span>;
  const next = chosenAppointment(found.data.rows);
  if (!next) return <>--</>;
  return (
    <>
      {next.local_starts || mdyTime(next.starts_at)} ({APPOINTMENT_STATUS[next.status] ?? words(next.status)})
    </>
  );
}

/** "My Team": the patient's team conversation (the same one the compliance and chat
 *  screens open), opened (and joined) when the tab is shown. */
export function PatientTeamChat({ contactId }: { contactId: string }) {
  const { tenant } = useWorkspace();
  const client = useQueryClient();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const [text, setText] = useState("");
  const channel = useQuery({
    queryKey: ["classic", "po", "team-channel", tenant.id, contactId],
    retry: false,
    staleTime: 5 * 60_000,
    queryFn: () => openPatientChat(tenant.id, contactId, "team"),
  });
  const channelId = channel.data?.id ?? "";
  const posts = useQuery({
    queryKey: ["classic", "po", "team-posts", tenant.id, channelId],
    enabled: Boolean(channelId),
    retry: false,
    queryFn: async () => {
      const found = await fetchPosts(tenant.id, channelId);
      void markRead(tenant.id, channelId).catch(() => undefined);
      return [...found.posts].sort((a, b) => a.created_at.localeCompare(b.created_at));
    },
  });
  const send = useMutation({
    mutationFn: () => writePost(tenant.id, channelId, { body: text.trim(), mentions: [], everyone: false }),
    onSuccess: () => {
      setText("");
      void client.invalidateQueries({ queryKey: ["classic", "po", "team-posts", tenant.id, channelId] });
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const canWrite = access.canWrite("chat.use") && !channel.data?.archived;
  return (
    <LoadState loading={channel.isPending || (Boolean(channelId) && posts.isPending)} error={channel.error ?? posts.error}>
      <div aria-label="My Team messages">
        {(posts.data ?? []).length === 0 ? <p className="cc-loading">No messages yet. Write the first one for your team.</p> : null}
        <ul className="pb-list-items">
          {(posts.data ?? []).map((post) => (
            <li key={post.id} className="pb-note-card" data-seen="true">
              <div className="pb-note-line">
                <b>{post.author_name}</b>
                <span className="pb-time">{mdyTime(post.created_at)}</span>
              </div>
              <p style={{ margin: "4px 0", whiteSpace: "pre-wrap" }}>{post.deleted ? <i>Message deleted</i> : post.body}</p>
            </li>
          ))}
        </ul>
        {canWrite ? (
          <div className="po-toolbar">
            <TextArea label="Message" rows={2} value={text} onChange={(event) => setText(event.target.value)} />
            <button type="button" className="cc-btn" disabled={!text.trim() || send.isPending} onClick={() => send.mutate()}>
              <Send size={14} aria-hidden /> Send
            </button>
          </div>
        ) : null}
      </div>
    </LoadState>
  );
}

const CHANNEL_LABEL = new Map(MESSAGE_CHANNELS.map((item) => [item.value as string, item.label]));

/** "External": the texts, emails, faxes and calls to and from the patient, newest first. */
export function PatientMessages({ contactId }: { contactId: string }) {
  const { tenant } = useWorkspace();
  const messages = useQuery({
    queryKey: ["classic", "po", "patient-messages", tenant.id, contactId],
    retry: false,
    queryFn: () => fetchMessages(tenant.id, { contact_id: contactId, limit: 100 }),
  });
  const rows = [...(messages.data?.rows ?? [])].sort((a, b) => (b.sent_at ?? b.created_at).localeCompare(a.sent_at ?? a.created_at));
  return (
    <LoadState loading={messages.isPending} error={messages.error}>
      {rows.length === 0 ? <p className="cc-loading">No messages with this patient.</p> : null}
      <ul className="pb-list-items" aria-label="External messages">
        {rows.map((message) => (
          <li key={message.id} className="pb-note-card" data-seen="true">
            <div className="pb-note-line">
              <b>{message.direction === "in" ?"From patient" : "To patient"}</b>
              <span>{CHANNEL_LABEL.get(message.channel) ?? words(message.channel)}</span>
              <span>{MESSAGE_STATUS[message.status] ?? words(message.status)}</span>
              <span className="pb-time">{mdyTime(message.sent_at ?? message.created_at)}</span>
            </div>
            {message.body ? <p style={{ margin: "4px 0", whiteSpace: "pre-wrap" }}>{message.body}</p> : null}
            {message.problem ? <p className="cc-field-hint">{message.problem}</p> : null}
          </li>
        ))}
      </ul>
    </LoadState>
  );
}

import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { Clock, FileText, Info, MessageSquare, MessagesSquare, NotebookPen, Paperclip, Plus, Send, UserPlus, Users, Video, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { useWorkspace } from "../../../app/WorkspaceContext";
import { fetchPosts, inviteGuest, markRead, openPatientChat, writePost, type PatientChatScope } from "../../../features/chat/api";
import type { Contact } from "../../../features/contacts/api";
import { readBase64, UPLOAD_LIMIT, UPLOAD_TYPES, uploadDocument } from "../../../features/documents/api";
import { fetchMessages, fetchTemplates, MESSAGE_STATUS, RESENDABLE, resendMessage, sendDocument, sendNumberText, sendText, type Message } from "../../../features/messaging/api";
import { fetchFormNeeds, fetchOrders, printForm, STATUS_LABEL } from "../../../features/orders/api";
import { VideoVisitsPanel } from "../../../features/portal/VideoVisits";
import { addNote, fetchNotes, type WorkNote } from "../../../features/workqueue/api";
import { messageOf } from "../../../lib/api";
import { Checkbox, Dialog, PatientHeaderCard, SelectField, TextArea, TextField, useClassicAccess, useClassicToast, useConfirm } from "../../components";
import { contactName, dateText, dateTimeText, DropMenu, listOptions, phoneText, usePeople, useReferenceLists } from "./common";
import { isInbound, type Conversation } from "./conversations";

/** The middle pane of the old Patient Dashboard: the patient header and the chat tabs. */

export type ChatTab = "patient" | "team" | "external" | "notes" | "timeline";

export const CHAT_TABS: { id: ChatTab; label: string; tip: string; icon: typeof MessageSquare }[] = [
  { id: "patient", label: "Patient Conv", tip: "Patient Conversation", icon: MessageSquare },
  { id: "team", label: "My Team", tip: "My Team", icon: Users },
  { id: "external", label: "External", tip: "External", icon: MessagesSquare },
  { id: "notes", label: "Notes", tip: "Notes", icon: NotebookPen },
  { id: "timeline", label: "Communication Timeline", tip: "Communication Timeline", icon: Clock },
];

export const DND_MESSAGE =
  "This patient is marked as DND (patient opted out from receiving text message), do you still want to send a text message?";

const at = (message: Message) => message.sent_at ?? message.created_at;

export function ConversationPanel({
  conversation,
  contact,
  unregisteredTexts,
  tab,
  onTab,
  onToggleInfo,
}: {
  conversation: Conversation | null;
  contact: Contact | undefined;
  /** For a number with no patient: its texts, from the list. */
  unregisteredTexts: Message[];
  tab: ChatTab;
  onTab: (tab: ChatTab) => void;
  onToggleInfo: () => void;
}) {
  if (!conversation) {
    return (
      <section className="cp-conversation" aria-label="Conversation">
        <div className="cp-empty-chat">
          <MessageSquare size={96} aria-hidden />
          <span>Please select chat to view detail.</span>
        </div>
      </section>
    );
  }
  const registered = Boolean(conversation.contactId);
  const name = registered ? contactName(contact) : phoneText(conversation.address);
  const tabs = registered ? CHAT_TABS : CHAT_TABS.filter((item) => item.id === "patient");
  const shown = tabs.some((item) => item.id === tab) ? tab : "patient";

  return (
    <section className="cp-conversation" aria-label="Conversation">
      {registered ? (
        <div className="cp-conv-head">
          <PatientHeaderCard
            name={name}
            dateOfBirth={dateText(contact?.dob)}
            mobile={phoneText(contact?.mobile || conversation.address)}
            email={contact?.email}
            alert={contact?.do_not_contact ? <span className="cp-waiting">DND Active</span> : undefined}
            actions={
              <button type="button" className="cp-icon-btn" title="Patient information" aria-label="Patient information" onClick={onToggleInfo}>
                <Info size={18} aria-hidden />
              </button>
            }
          />
        </div>
      ) : null}
      <div className="cp-chat-tabs" role="tablist" aria-label="Chat">
        {tabs.map((item) => {
          const Icon = item.icon;
          return (
            <button key={item.id} type="button" role="tab" className="cp-chat-tab" aria-selected={shown === item.id} title={item.tip} onClick={() => onTab(item.id)}>
              <Icon size={18} aria-hidden />
              <span>{item.label}</span>
            </button>
          );
        })}
      </div>
      {shown === "patient" ? <PatientThread conversation={conversation} contact={contact} unregisteredTexts={unregisteredTexts} /> : null}
      {shown === "team" && conversation.contactId ? <PatientChatPane key={`team-${conversation.contactId}`} contactId={conversation.contactId} scope="team" /> : null}
      {shown === "external" && conversation.contactId ? (
        <PatientChatPane key={`external-${conversation.contactId}`} contactId={conversation.contactId} scope="external" />
      ) : null}
      {shown === "notes" && conversation.contactId ? <NotesPane contactId={conversation.contactId} /> : null}
      {shown === "timeline" && conversation.contactId ? <TimelinePane contactId={conversation.contactId} /> : null}
    </section>
  );
}

function PatientThread({ conversation, contact, unregisteredTexts }: { conversation: Conversation; contact: Contact | undefined; unregisteredTexts: Message[] }) {
  const { tenant } = useWorkspace();
  const client = useQueryClient();
  const toast = useClassicToast();
  const confirm = useConfirm();
  const access = useClassicAccess();
  const contactId = conversation.contactId;
  const canSend = access.canWrite("messaging.send");
  const [dialog, setDialog] = useState<"" | "template" | "video" | "forms">("");
  const [text, setText] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [fileError, setFileError] = useState("");
  const picker = useRef<HTMLInputElement>(null);

  const thread = useQuery({
    queryKey: ["classic", "chat-thread", tenant.id, contactId],
    enabled: Boolean(contactId),
    retry: false,
    queryFn: () => fetchMessages(tenant.id, { contact_id: contactId ?? "", limit: 200 }),
  });
  const templates = useQuery({
    queryKey: ["classic", "text-templates", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: () => fetchTemplates(tenant.id).catch(() => []),
  });

  const texts = (contactId ? (thread.data?.rows ?? []) : unregisteredTexts)
    .filter((message) => message.channel === "text" || message.channel === "sms")
    .sort((a, b) => at(a).localeCompare(at(b)));

  const refresh = () => {
    void client.invalidateQueries({ queryKey: ["classic", "chat-thread", tenant.id, contactId] });
    void client.invalidateQueries({ queryKey: ["classic", "chat-messages", tenant.id] });
  };

  const send = useMutation({
    mutationFn: async () => {
      if (!contactId) {
        // A number with no patient: a reply only, while it texted in within 30 days.
        if (text.trim()) await sendNumberText(tenant.id, conversation.address, text);
        return;
      }
      for (const file of files) {
        const stored = await uploadDocument(tenant.id, {
          owner_type: "contact",
          owner_id: contactId,
          kind: "OT",
          title: file.name,
          content_type: file.type || "application/octet-stream",
          data: await readBase64(file),
        });
        await sendDocument(tenant.id, contactId, stored.id, 3);
      }
      if (text.trim()) await sendText(tenant.id, contactId, text, "care");
    },
    onSuccess: () => {
      setText("");
      setFiles([]);
      refresh();
    },
    onError: (error) => toast.error(messageOf(error)),
  });

  const resend = useMutation({
    mutationFn: (id: string) => resendMessage(tenant.id, id),
    onSuccess: () => {
      toast.success("Message sent again.");
      refresh();
    },
    onError: (error) => toast.error(messageOf(error)),
  });

  const submit = async () => {
    if (!canSend || send.isPending || (!text.trim() && !files.length)) return;
    if (contact?.do_not_contact && !(await confirm({ title: "Alert", message: DND_MESSAGE, confirmLabel: "Yes", cancelLabel: "No" }))) return;
    send.mutate();
  };

  const addFiles = (list: FileList | null) => {
    setFileError("");
    const chosen = [...(list ?? [])];
    for (const file of chosen) {
      if (file.size > UPLOAD_LIMIT) {
        setFileError("Please upload file with size of 25 MB or less!");
        return;
      }
      if (file.type && !UPLOAD_TYPES.includes(file.type)) {
        setFileError("Unsupported file type!");
        return;
      }
      if (files.some((other) => other.name === file.name)) {
        setFileError("File already exists.");
        return;
      }
    }
    setFiles([...files, ...chosen]);
  };

  return (
    <>
      <div className="cp-thread" aria-label="Messages" aria-live="polite">
        {thread.isPending && contactId ? <p className="cc-loading">Loading…</p> : null}
        {thread.error ? <p role="alert">{messageOf(thread.error)}</p> : null}
        {!thread.isPending && texts.length === 0 ? <p className="cc-loading">No messages yet.</p> : null}
        {texts.map((message) => {
          const failed = RESENDABLE.includes(message.status);
          return (
            <div key={message.id} className={`cp-bubble${isInbound(message) ? "" : " cp-out"}`}>
              {message.body}
              <div className="cp-bubble-meta">
                <span>{dateTimeText(at(message))}</span>
                {isInbound(message) ? null : (
                  <span className={failed ? "cp-bubble-failed" : undefined}>
                    {MESSAGE_STATUS[message.status] ?? message.status}
                    {failed && canSend ? (
                      <>
                        {" "}
                        <button type="button" className="cc-btn cc-btn-stroked" style={{ height: 20, padding: "0 6px" }} onClick={() => resend.mutate(message.id)}>
                          Resend
                        </button>
                      </>
                    ) : null}
                  </span>
                )}
              </div>
            </div>
          );
        })}
      </div>
      {files.length || fileError ? (
        <div className="cp-files" aria-label="Files to send">
          {files.map((file) => (
            <span key={file.name} className="cp-file-chip" title={file.name}>
              {file.name}
              <button type="button" className="cp-icon-btn" style={{ minWidth: 18, height: 18 }} aria-label={`Remove ${file.name}`} onClick={() => setFiles(files.filter((other) => other !== file))}>
                <X size={12} aria-hidden />
              </button>
            </span>
          ))}
          {fileError ? (
            <span className="cp-file-chip cp-error-chip" role="alert">
              {fileError}
            </span>
          ) : null}
        </div>
      ) : null}
      <div className="cp-composer">
        <DropMenu
          label="Chat actions"
          align="left"
          trigger={<Plus size={18} aria-hidden />}
          items={[
            { label: "Attach File", icon: <Paperclip size={16} aria-hidden />, disabled: !canSend, hidden: !contactId, onClick: () => picker.current?.click() },
            { label: "Text Template", icon: <FileText size={16} aria-hidden />, disabled: !canSend, onClick: () => setDialog("template") },
            { label: "Send Video Meet", icon: <Video size={16} aria-hidden />, hidden: !contactId || !access.canWrite("portal.video"), onClick: () => setDialog("video") },
            { label: "PE - Forms", icon: <FileText size={16} aria-hidden />, disabled: !canSend, hidden: !contactId, onClick: () => setDialog("forms") },
          ]}
        />
        <input ref={picker} type="file" hidden multiple accept={UPLOAD_TYPES.join(",")} aria-label="Attach File" onChange={(event) => addFiles(event.target.files)} />
        <textarea
          aria-label="Enter Text"
          placeholder={contactId ? "Enter Text" : "Reply to this number"}
          rows={1}
          value={text}
          disabled={!canSend}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              void submit();
            }
          }}
        />
        <button type="button" className="cp-send" aria-label="Send" disabled={!canSend || send.isPending} onClick={() => void submit()}>
          <Send size={18} aria-hidden />
        </button>
      </div>
      {!contactId ? (
        <p style={{ margin: "0 8px 8px", fontSize: 12 }}>A number with no patient can be answered for 30 days after its last text, unless it said STOP.</p>
      ) : null}
      {dialog === "template" ? (
        <TemplateDialog
          templates={(templates.data ?? []).filter((template) => template.channel === "text")}
          loading={templates.isPending}
          onPick={(body) => {
            setText(body);
            setDialog("");
          }}
          onClose={() => setDialog("")}
        />
      ) : null}
      {dialog === "video" && contactId ? (
        <Dialog
          title="Send Video Meet"
          width={720}
          onClose={() => setDialog("")}
          actions={
            <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setDialog("")}>
              Close
            </button>
          }
        >
          <VideoVisitsPanel contactId={contactId} />
        </Dialog>
      ) : null}
      {dialog === "forms" && contactId ? (
        <FormsDialog
          contactId={contactId}
          onSent={() => {
            setDialog("");
            refresh();
          }}
          onClose={() => setDialog("")}
        />
      ) : null}
    </>
  );
}

/** A patient's "My Team" or "External" conversation: a private team-chat channel tied to
 *  the patient. Outside members (doctors, facilities) are invited to the external one. */
function PatientChatPane({ contactId, scope }: { contactId: string; scope: PatientChatScope }) {
  const { tenant } = useWorkspace();
  const client = useQueryClient();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const canUse = access.canWrite("chat.use");
  const [text, setText] = useState("");
  const [inviting, setInviting] = useState(false);
  const channel = useQuery({
    queryKey: ["classic", "patient-chat", tenant.id, contactId, scope],
    enabled: canUse,
    retry: false,
    staleTime: 5 * 60_000,
    queryFn: () => openPatientChat(tenant.id, contactId, scope),
  });
  const channelId = channel.data?.id ?? "";
  const posts = useQuery({
    queryKey: ["classic", "patient-chat-posts", tenant.id, channelId],
    enabled: Boolean(channelId),
    retry: false,
    refetchInterval: 15_000,
    queryFn: () => fetchPosts(tenant.id, channelId),
  });
  const newest = posts.data?.posts[0]?.id ?? "";
  useEffect(() => {
    if (!channelId || !newest) return;
    markRead(tenant.id, channelId)
      .then(() => client.invalidateQueries({ queryKey: ["classic", "chat-patient-counts", tenant.id] }))
      .catch(() => undefined);
  }, [tenant.id, channelId, newest, client]);
  const send = useMutation({
    mutationFn: () => writePost(tenant.id, channelId, { body: text.trim(), mentions: [], everyone: false }),
    onSuccess: () => {
      setText("");
      void client.invalidateQueries({ queryKey: ["classic", "patient-chat-posts", tenant.id, channelId] });
    },
    onError: (failure) => toast.error(messageOf(failure)),
  });
  const title = scope === "team" ? "My Team" : "External";
  if (!canUse) return <p className="cc-loading cp-pane-body">You do not have access to team chat.</p>;
  const shown = [...(posts.data?.posts ?? [])].filter((post) => !post.deleted).sort((a, b) => a.created_at.localeCompare(b.created_at));
  return (
    <>
      {scope === "external" && access.canWrite("chat.outside") ? (
        <div className="cp-section-head" style={{ margin: "8px 8px 0" }}>
          <span>Outside members are invited by email and join with the link they get.</span>
          <button type="button" className="cc-btn cc-btn-stroked" disabled={!channelId} onClick={() => setInviting(true)}>
            <UserPlus size={14} aria-hidden /> Invite
          </button>
        </div>
      ) : null}
      <div className="cp-thread" aria-label={`${title} messages`} aria-live="polite">
        {channel.isPending || (channelId && posts.isPending) ? <p className="cc-loading">Loading…</p> : null}
        {channel.error ? <p role="alert">{messageOf(channel.error)}</p> : null}
        {posts.error ? <p role="alert">{messageOf(posts.error)}</p> : null}
        {channelId && !posts.isPending && !shown.length ? <p className="cc-loading">No messages yet.</p> : null}
        {shown.map((post) => (
          <div key={post.id} className={`cp-bubble${post.mine ? " cp-out" : ""}`}>
            {post.mine ? null : <strong style={{ display: "block", fontSize: 12 }}>{post.author_name}</strong>}
            {post.body}
            <div className="cp-bubble-meta">
              <span>{dateTimeText(post.created_at)}</span>
            </div>
          </div>
        ))}
      </div>
      <div className="cp-composer">
        <textarea
          aria-label={`Message ${title}`}
          placeholder="Enter Text"
          rows={1}
          value={text}
          disabled={!channelId}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              if (text.trim() && !send.isPending) send.mutate();
            }
          }}
        />
        <button type="button" className="cp-send" aria-label="Send" disabled={!channelId || !text.trim() || send.isPending} onClick={() => send.mutate()}>
          <Send size={18} aria-hidden />
        </button>
      </div>
      {inviting ? <InviteDialog channelId={channelId} onClose={() => setInviting(false)} /> : null}
    </>
  );
}

function InviteDialog({ channelId, onClose }: { channelId: string; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [link, setLink] = useState("");
  const invite = useMutation({
    mutationFn: () => inviteGuest(tenant.id, channelId, name.trim(), email.trim()),
    onSuccess: (found) => {
      if (found.emailed) {
        toast.success(`Invitation emailed to ${found.email}.`);
        onClose();
      } else {
        setLink(found.link);
      }
    },
    onError: (failure) => toast.error(messageOf(failure)),
  });
  return (
    <Dialog
      title="Invite an outside member"
      onClose={onClose}
      actions={
        <>
          {link ? null : (
            <button type="button" className="cc-btn cc-btn-accent" disabled={!name.trim() || !email.trim() || invite.isPending} onClick={() => invite.mutate()}>
              Invite
            </button>
          )}
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            {link ? "Close" : "Cancel"}
          </button>
        </>
      }
    >
      {link ? (
        <p role="status">The email could not be sent. Give them this link: {link}</p>
      ) : (
        <div className="cc-form">
          <TextField label="Name" required value={name} onChange={(event) => setName(event.target.value)} />
          <TextField label="Email" required type="email" value={email} onChange={(event) => setEmail(event.target.value)} />
        </div>
      )}
    </Dialog>
  );
}

function TemplateDialog({
  templates,
  loading,
  onPick,
  onClose,
}: {
  templates: { key: string; owner: string; label: string; body: string }[];
  loading: boolean;
  onPick: (body: string) => void;
  onClose: () => void;
}) {
  const [chosen, setChosen] = useState("");
  const template = templates.find((item) => `${item.owner}/${item.key}` === chosen);
  return (
    <Dialog
      title="Text Template"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-accent" disabled={!template} onClick={() => template && onPick(template.body)}>
            Use Template
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      {loading ? <p className="cc-loading">Loading…</p> : null}
      {!loading && !templates.length ? <p>No text templates yet. Add them in Settings, Message templates.</p> : null}
      {templates.length ? (
        <SelectField
          label="Template"
          placeholder="Select"
          options={templates.map((item) => ({ value: `${item.owner}/${item.key}`, label: item.label }))}
          value={chosen}
          onChange={(event) => setChosen(event.target.value)}
        />
      ) : null}
      {template ? <p style={{ whiteSpace: "pre-wrap" }}>{template.body}</p> : null}
    </Dialog>
  );
}

/** "PE - Forms": print one of an order's forms and text the patient a secure link to it. */
function FormsDialog({ contactId, onSent, onClose }: { contactId: string; onSent: () => void; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [orderId, setOrderId] = useState("");
  const [kind, setKind] = useState("");
  const orders = useQuery({
    queryKey: ["classic", "chat-patient-orders", tenant.id, contactId],
    retry: false,
    queryFn: () => fetchOrders(tenant.id, { contact_id: contactId, limit: 50 }),
  });
  const needs = useQuery({
    queryKey: ["classic", "chat-order-forms", tenant.id, orderId],
    enabled: Boolean(orderId),
    retry: false,
    queryFn: () => fetchFormNeeds(tenant.id, orderId),
  });
  const send = useMutation({
    mutationFn: async () => {
      const form = await printForm(tenant.id, orderId, kind);
      await sendDocument(tenant.id, contactId, form.current_document_id, 3);
      return form;
    },
    onSuccess: (form) => {
      toast.success(`${form.title} sent to the patient.`);
      onSent();
    },
    onError: (failure) => toast.error(messageOf(failure)),
  });
  return (
    <Dialog
      title="PE - Forms"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-accent" disabled={!orderId || !kind || send.isPending} onClick={() => send.mutate()}>
            Send
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <p>The form is printed from the order as it is now, filed with its documents, and the patient gets a secure link that works for 3 days.</p>
      {orders.error ? <p role="alert">{messageOf(orders.error)}</p> : null}
      <div className="cc-form">
        <SelectField
          label="Order"
          required
          placeholder={orders.isPending ? "Loading…" : "Select"}
          options={(orders.data?.rows ?? []).map((order) => ({ value: order.id, label: `${order.number} · ${STATUS_LABEL[order.status] ?? order.status}` }))}
          value={orderId}
          onChange={(event) => {
            setOrderId(event.target.value);
            setKind("");
          }}
        />
        <SelectField
          label="Form"
          required
          placeholder={orderId && needs.isPending ? "Loading…" : "Select"}
          options={(needs.data ?? []).map((need) => ({ value: need.kind, label: need.title }))}
          value={kind}
          disabled={!orderId}
          onChange={(event) => setKind(event.target.value)}
        />
      </div>
      {needs.error ? <p role="alert">{messageOf(needs.error)}</p> : null}
    </Dialog>
  );
}

function NotesPane({ contactId }: { contactId: string }) {
  const { tenant } = useWorkspace();
  const client = useQueryClient();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const [adding, setAdding] = useState(false);
  const [text, setText] = useState("");
  const [pinned, setPinned] = useState(false);
  const [noteType, setNoteType] = useState("");
  const [severity, setSeverity] = useState("");
  const [assignTo, setAssignTo] = useState("");
  const [orderId, setOrderId] = useState("");
  const [error, setError] = useState("");
  const lists = useReferenceLists();
  const people = usePeople();
  const notes = useQuery({
    queryKey: ["classic", "chat-notes", tenant.id, contactId],
    retry: false,
    queryFn: () => fetchNotes(tenant.id, { record_type: "contact", record_id: contactId, limit: 100 }),
  });
  const orders = useQuery({
    queryKey: ["classic", "chat-patient-orders", tenant.id, contactId],
    retry: false,
    queryFn: () => fetchOrders(tenant.id, { contact_id: contactId, limit: 50 }),
  });
  const orderRows = orders.data?.rows ?? [];
  // The notes written on the patient's orders show with the patient's own.
  const orderNotes = useQueries({
    queries: orderRows.map((order) => ({
      queryKey: ["classic", "chat-notes", tenant.id, contactId, order.id],
      retry: false,
      queryFn: () => fetchNotes(tenant.id, { record_type: "order", record_id: order.id, limit: 50 }).catch(() => ({ rows: [] as WorkNote[], total: 0 })),
    })),
  });
  const save = useMutation({
    mutationFn: () =>
      addNote(tenant.id, {
        record_type: orderId ? "order" : "contact",
        record_id: orderId || contactId,
        text: text.trim(),
        pinned,
        kind: noteType,
        severity,
        assigned_to: assignTo || null,
      }),
    onSuccess: () => {
      toast.success("Note added successfully.");
      setAdding(false);
      setText("");
      setPinned(false);
      setNoteType("");
      setSeverity("");
      setAssignTo("");
      setOrderId("");
      void client.invalidateQueries({ queryKey: ["classic", "chat-notes", tenant.id, contactId] });
      void client.invalidateQueries({ queryKey: ["classic", "chat-note-count", tenant.id, contactId] });
    },
    onError: (failure) => toast.error(messageOf(failure)),
  });
  const rows = [...(notes.data?.rows ?? []), ...orderNotes.flatMap((found) => found.data?.rows ?? [])].sort((a, b) => b.created_at.localeCompare(a.created_at));
  const open = rows.filter((note) => note.state !== "closed");
  const closed = rows.filter((note) => note.state === "closed");

  return (
    <div className="cp-pane-body">
      <div className="cp-section-head" style={{ marginTop: 0 }}>
        <span>Notes</span>
        {access.canWrite("workqueue.change") && !adding ? (
          <button type="button" className="cc-btn cc-btn-accent" onClick={() => setAdding(true)}>
            Add Note
          </button>
        ) : null}
      </div>
      {adding ? (
        <form
          className="cc-card"
          style={{ padding: 12, marginBottom: 12 }}
          onSubmit={(event) => {
            event.preventDefault();
            if (!text.trim()) {
              setError("Note is Required");
              return;
            }
            setError("");
            save.mutate();
          }}
        >
          <TextArea label="Note" required rows={4} value={text} error={error} onChange={(event) => setText(event.target.value)} />
          <div className="cc-form">
            <SelectField
              label="Note Type"
              placeholder="Select"
              options={listOptions(lists, "note_type", "workqueue")}
              value={noteType}
              onChange={(event) => setNoteType(event.target.value)}
            />
            <SelectField
              label="Severity"
              placeholder="Select"
              options={listOptions(lists, "note_severity", "workqueue")}
              value={severity}
              onChange={(event) => setSeverity(event.target.value)}
            />
            <SelectField
              label="Assign To"
              placeholder="Select"
              options={people.map((person) => ({ value: person.user_id, label: person.full_name || person.email }))}
              value={assignTo}
              onChange={(event) => setAssignTo(event.target.value)}
            />
            <SelectField
              label="Order"
              placeholder="Select"
              options={orderRows.map((order) => ({ value: order.id, label: order.number }))}
              value={orderId}
              onChange={(event) => setOrderId(event.target.value)}
            />
          </div>
          <Checkbox label="Pin this note" checked={pinned} onChange={(event) => setPinned(event.target.checked)} />
          <div className="cc-dialog-actions" style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
            <button type="submit" className="cc-btn cc-btn-accent" disabled={save.isPending}>
              Save
            </button>
            <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setAdding(false)}>
              Cancel
            </button>
          </div>
        </form>
      ) : null}
      {notes.isPending ? <p className="cc-loading">Loading…</p> : null}
      {notes.error ? <p role="alert">{messageOf(notes.error)}</p> : null}
      {!notes.isPending && !rows.length && !adding ? <p className="cc-loading">No data found to display.</p> : null}
      {open.length ? <NoteList title="Open Notes" notes={open} /> : null}
      {closed.length ? <NoteList title="Closed Notes" notes={closed} closed /> : null}
    </div>
  );
}

function NoteList({ title, notes, closed }: { title: string; notes: WorkNote[]; closed?: boolean }) {
  return (
    <section aria-label={title}>
      <h3 style={{ fontSize: 14, margin: "8px 0" }}>
        {title} ({notes.length})
      </h3>
      {notes.map((note) => (
        <article key={note.id} className={`cp-note${closed ? " cp-closed" : ""}`}>
          <div className="cp-note-head">
            <span>{note.pinned ? "Pinned · " : ""}{note.severity || note.kind || "Note"}</span>
            <span>{dateTimeText(note.created_at)}</span>
          </div>
          <div style={{ whiteSpace: "pre-wrap" }}>{note.text}</div>
        </article>
      ))}
    </section>
  );
}

const CHANNEL: Record<string, string> = { text: "Text", email: "Email", fax: "Fax", portal: "Portal", voice: "Call" };

function TimelinePane({ contactId }: { contactId: string }) {
  const { tenant } = useWorkspace();
  const messages = useQuery({
    queryKey: ["classic", "chat-thread", tenant.id, contactId],
    retry: false,
    queryFn: () => fetchMessages(tenant.id, { contact_id: contactId, limit: 200 }),
  });
  const rows = [...(messages.data?.rows ?? [])].sort((a, b) => at(b).localeCompare(at(a)));
  return (
    <div className="cp-pane-body" aria-label="Communication Timeline">
      {messages.isPending ? <p className="cc-loading">Loading…</p> : null}
      {messages.error ? <p role="alert">{messageOf(messages.error)}</p> : null}
      {!messages.isPending && !rows.length ? <p className="cc-loading">No data found to display.</p> : null}
      <ol className="cp-timeline">
        {rows.map((message) => (
          <li key={message.id}>
            <strong>
              {CHANNEL[message.channel] ?? message.channel} {isInbound(message) ? "received" : "sent"}
            </strong>{" "}
            <span style={{ color: "rgba(0,0,0,0.6)", fontSize: 12 }}>
              {dateTimeText(at(message))} · {MESSAGE_STATUS[message.status] ?? message.status}
            </span>
            <div style={{ whiteSpace: "pre-wrap" }}>{message.body}</div>
          </li>
        ))}
      </ol>
    </div>
  );
}

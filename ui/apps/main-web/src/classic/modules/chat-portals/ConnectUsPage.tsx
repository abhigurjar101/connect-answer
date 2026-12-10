import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ChevronRight, MailPlus, MessageSquare, Search, UserCheck, UserPlus, Users, UsersRound, UserX, X } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { useNavigate } from "react-router";

import { useWorkspace } from "../../../app/WorkspaceContext";
import { createChannel, fetchChannels, fetchChatPeople, openDirect, setMemberAdmin, type ChatChannel } from "../../../features/chat/api";
import { fetchContacts, nameOf, type Contact } from "../../../features/contacts/api";
import { fetchMessages, sendNumberText } from "../../../features/messaging/api";
import { messageOf } from "../../../lib/api";
import { Checkbox, Dialog, TextArea, TextField, useClassicAccess, useClassicHeader, useClassicToast } from "../../components";
import { ageText, Avatar, contactName, phoneText, useContacts } from "./common";
import { conversationsOf, lastAt, type Conversation } from "./conversations";
import "./chatPortals.css";

/**
 * The old header chat panel, "Connect Us": an accordion of Users, Teams, Conversation
 * Groups, Registered Patient and Unregistered Patient. The patient sections list the texting
 * conversations and open them in the Patient Dashboard. Users, Teams (open channels) and
 * Conversation Groups (private channels) are the team chat's, and open in Team chat.
 */

type Section = "user" | "group" | "convGroup" | "registered" | "unregistered";

const SEARCH_PLACEHOLDER: Record<Section, string> = {
  user: "Search Users",
  group: "Search Teams",
  convGroup: "Search Conversation Groups",
  registered: "Search Patient",
  unregistered: "Search Patient",
};

export function ConnectUsPage() {
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const [open, setOpen] = useState<Section | "">("registered");
  const [search, setSearch] = useState("");
  const [addGroup, setAddGroup] = useState<"" | "team" | "conversation">("");
  const [adHoc, setAdHoc] = useState(false);
  const [numberInfo, setNumberInfo] = useState<Conversation | null>(null);
  const [sortRegistered, setSortRegistered] = useState(false);
  const [sortUnregistered, setSortUnregistered] = useState(false);
  const access = useClassicAccess();
  const toast = useClassicToast();
  const canChat = access.canWrite("chat.use");
  useClassicHeader(useMemo(() => ({ title: "Connect Us" }), []));

  const people = useQuery({
    queryKey: ["classic", "chat-people", tenant.id],
    enabled: canChat && open === "user",
    retry: false,
    staleTime: 5 * 60_000,
    queryFn: () => fetchChatPeople(tenant.id).then((found) => found.people),
  });
  const channels = useQuery({
    queryKey: ["classic", "chat-channels", tenant.id],
    enabled: canChat,
    retry: false,
    refetchInterval: 30_000,
    queryFn: () => fetchChannels(tenant.id),
  });
  const direct = useMutation({
    mutationFn: (userId: string) => openDirect(tenant.id, [userId]),
    onSuccess: (channel) => void navigate(`/app/chat/${channel.id}`),
    onError: (error) => toast.error(messageOf(error)),
  });
  const term = search.trim().toLowerCase();
  const allChannels = [...(channels.data?.channels ?? []), ...(channels.data?.browse ?? [])].filter((channel) => channel.kind === "channel" && !channel.archived);
  const teams = allChannels.filter((channel) => !channel.private && (!term || channel.title.toLowerCase().includes(term)));
  const groups = allChannels.filter((channel) => channel.private && (!term || channel.title.toLowerCase().includes(term)));
  const users = (people.data ?? []).filter((person) => !term || person.name.toLowerCase().includes(term));

  const messages = useQuery({
    queryKey: ["classic", "chat-messages", tenant.id],
    retry: false,
    queryFn: () => fetchMessages(tenant.id, { limit: 200 }),
  });
  const all = useMemo(() => conversationsOf(messages.data?.rows ?? []), [messages.data]);
  const contacts = useContacts(all.map((conversation) => conversation.contactId));
  const nameFor = (conversation: Conversation) =>
    conversation.contactId ? contactName(contacts.get(conversation.contactId), phoneText(conversation.address)) : phoneText(conversation.address);
  const matching = (registered: boolean) =>
    all
      .filter((conversation) => Boolean(conversation.contactId) === registered)
      .filter((conversation) => !search.trim() || `${nameFor(conversation)} ${conversation.address}`.toLowerCase().includes(search.trim().toLowerCase()));
  const byUnread = (list: Conversation[], on: boolean) => (on ? [...list].sort((a, b) => b.waiting - a.waiting) : list);
  const registered = byUnread(matching(true), sortRegistered);
  const unregistered = byUnread(matching(false), sortUnregistered);
  const waiting = (list: Conversation[]) => list.filter((conversation) => conversation.waiting > 0).length;

  const toggle = (section: Section) => {
    setOpen(open === section ? "" : section);
    setSearch("");
  };

  const searchBox = (section: Section) => (
    <label className="cp-search-box" style={{ margin: "6px 8px" }}>
      <Search size={16} aria-hidden />
      <input aria-label={SEARCH_PLACEHOLDER[section]} placeholder={SEARCH_PLACEHOLDER[section]} value={search} onChange={(event) => setSearch(event.target.value)} />
      {search ? (
        <button type="button" className="cp-icon-btn" aria-label="Clear search" onClick={() => setSearch("")}>
          <X size={14} aria-hidden />
        </button>
      ) : null}
    </label>
  );

  const list = (rows: Conversation[]) => (
    <ul className="cp-rows" style={{ maxHeight: 420 }}>
      {messages.isPending ? <li className="cc-loading cp-row">Loading…</li> : null}
      {messages.error ? (
        <li className="cp-row" role="alert">
          {messageOf(messages.error)}
        </li>
      ) : null}
      {!messages.isPending && !rows.length ? <li className="cp-nodata">No data found to display.</li> : null}
      {rows.map((conversation) => (
        <li
          key={conversation.key}
          className="cp-row"
          tabIndex={0}
          onClick={() => (conversation.contactId ? void navigate(`/classic/chatDashboard?contact=${conversation.contactId}`) : setNumberInfo(conversation))}
          onKeyDown={(event) => {
            if (event.key === "Enter") (event.currentTarget as HTMLElement).click();
          }}
        >
          <Avatar name={conversation.contactId ? nameFor(conversation) : "#"} count={conversation.waiting || undefined} />
          <div className="cp-row-main">
            <div className="cp-row-name">
              <span className="cp-ellipsis">{nameFor(conversation)}</span>
            </div>
            <div className="cp-row-line">
              <span className="cp-ellipsis">{conversation.last.body}</span>
              <span style={{ flex: "none" }}>{ageText(lastAt(conversation))}</span>
            </div>
          </div>
        </li>
      ))}
    </ul>
  );

  return (
    <div className="cp-connect">
      <div className="cp-connect-head">
        <MessageSquare size={18} aria-hidden />
        <strong>Connect Us</strong>
      </div>
      <div className="cp-accordion">
        <AccordionSection id="user" title="Users" icon={<UsersRound size={18} aria-hidden />} open={open === "user"} onToggle={toggle}>
          {searchBox("user")}
          {!canChat ? <p style={{ margin: "6px 12px" }}>You do not have access to team chat.</p> : null}
          {canChat ? (
            <ul className="cp-rows" style={{ maxHeight: 420 }}>
              {people.isPending ? <li className="cc-loading cp-row">Loading…</li> : null}
              {people.error ? (
                <li className="cp-row" role="alert">
                  {messageOf(people.error)}
                </li>
              ) : null}
              {!people.isPending && !users.length ? <li className="cp-nodata">No data found to display.</li> : null}
              {users.map((person) => (
                <li
                  key={person.user_id}
                  className="cp-row"
                  tabIndex={0}
                  aria-disabled={direct.isPending}
                  onClick={() => direct.mutate(person.user_id)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") direct.mutate(person.user_id);
                  }}
                >
                  <Avatar name={person.name} />
                  <div className="cp-row-main">
                    <div className="cp-row-name">
                      <span className="cp-ellipsis">{person.name}</span>
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          ) : null}
        </AccordionSection>
        <AccordionSection
          id="group"
          title="Teams"
          icon={<Users size={18} aria-hidden />}
          open={open === "group"}
          onToggle={toggle}
          extra={
            <button type="button" className="cp-icon-btn" title="Add Team" aria-label="Add Team" onClick={(event) => { event.stopPropagation(); setAddGroup("team"); }}>
              <UserPlus size={18} aria-hidden />
            </button>
          }
        >
          {searchBox("group")}
          <ChannelRows canChat={canChat} loading={channels.isPending} error={channels.error} rows={teams} onOpen={(channel) => void navigate(`/app/chat/${channel.id}`)} />
        </AccordionSection>
        <AccordionSection
          id="convGroup"
          title="Conversation Groups"
          icon={<Users size={18} aria-hidden />}
          open={open === "convGroup"}
          onToggle={toggle}
          extra={
            <button
              type="button"
              className="cp-icon-btn"
              title="Add Conversation Group"
              aria-label="Add Conversation Group"
              onClick={(event) => { event.stopPropagation(); setAddGroup("conversation"); }}
            >
              <UserPlus size={18} aria-hidden />
            </button>
          }
        >
          {searchBox("convGroup")}
          <ChannelRows canChat={canChat} loading={channels.isPending} error={channels.error} rows={groups} onOpen={(channel) => void navigate(`/app/chat/${channel.id}`)} />
        </AccordionSection>
        <AccordionSection
          id="registered"
          title="Registered Patient"
          icon={<UserCheck size={18} aria-hidden />}
          count={waiting(registered)}
          open={open === "registered"}
          onToggle={toggle}
        >
          {searchBox("registered")}
          <div style={{ display: "flex", justifyContent: "flex-end", padding: "0 12px" }}>
            <Checkbox label="Sort by Unread" checked={sortRegistered} onChange={(event) => setSortRegistered(event.target.checked)} />
          </div>
          {list(registered)}
        </AccordionSection>
        <AccordionSection
          id="unregistered"
          title="Unregistered Patient"
          icon={<UserX size={18} aria-hidden />}
          count={waiting(unregistered)}
          open={open === "unregistered"}
          onToggle={toggle}
          extra={
            <button type="button" className="cp-icon-btn" title="Ad-Hoc Text" aria-label="Ad-Hoc Text" onClick={(event) => { event.stopPropagation(); setAdHoc(true); }}>
              <MailPlus size={18} aria-hidden />
            </button>
          }
        >
          {searchBox("unregistered")}
          <div style={{ display: "flex", justifyContent: "flex-end", padding: "0 12px" }}>
            <Checkbox label="Sort by Unread" checked={sortUnregistered} onChange={(event) => setSortUnregistered(event.target.checked)} />
          </div>
          {list(unregistered)}
        </AccordionSection>
      </div>
      {addGroup ? (
        <AddGroupDialog
          kind={addGroup}
          onClose={() => setAddGroup("")}
          onSaved={(channel) => {
            setAddGroup("");
            void navigate(`/app/chat/${channel.id}`);
          }}
        />
      ) : null}
      {adHoc ? <AdHocTextDialog onClose={() => setAdHoc(false)} /> : null}
      {numberInfo ? <PatientInfoDialog number={numberInfo.address} onClose={() => setNumberInfo(null)} /> : null}
    </div>
  );
}

function AccordionSection({
  id,
  title,
  icon,
  count,
  open,
  onToggle,
  extra,
  children,
}: {
  id: Section;
  title: string;
  icon: ReactNode;
  count?: number;
  open: boolean;
  onToggle: (section: Section) => void;
  extra?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section aria-label={title}>
      <div style={{ display: "flex", alignItems: "center", paddingRight: 8 }}>
        <button type="button" className="cp-accordion-head" aria-expanded={open} onClick={() => onToggle(id)}>
          {icon}
          <span>{title}</span>
          {count ? <span className="cp-waiting">({count})</span> : null}
          <span className="cp-grow" />
          {open ? <ChevronDown size={16} aria-hidden /> : <ChevronRight size={16} aria-hidden />}
        </button>
        {extra}
      </div>
      {open ? <div className="cp-accordion-body">{children}</div> : null}
    </section>
  );
}

function ChannelRows({
  canChat,
  loading,
  error,
  rows,
  onOpen,
}: {
  canChat: boolean;
  loading: boolean;
  error: unknown;
  rows: ChatChannel[];
  onOpen: (channel: ChatChannel) => void;
}) {
  if (!canChat) return <p style={{ margin: "6px 12px" }}>You do not have access to team chat.</p>;
  return (
    <ul className="cp-rows" style={{ maxHeight: 420 }}>
      {loading ? <li className="cc-loading cp-row">Loading…</li> : null}
      {error ? (
        <li className="cp-row" role="alert">
          {messageOf(error)}
        </li>
      ) : null}
      {!loading && !error && !rows.length ? <li className="cp-nodata">No data found to display.</li> : null}
      {rows.map((channel) => (
        <li
          key={channel.id}
          className="cp-row"
          tabIndex={0}
          onClick={() => onOpen(channel)}
          onKeyDown={(event) => {
            if (event.key === "Enter") onOpen(channel);
          }}
        >
          <Avatar name={channel.title} count={channel.unread || undefined} />
          <div className="cp-row-main">
            <div className="cp-row-name">
              <span className="cp-ellipsis">{channel.title}</span>
              {channel.member ? null : <span style={{ fontSize: 12 }}>Not joined</span>}
            </div>
            <div className="cp-row-line">
              <span className="cp-ellipsis">{channel.topic}</span>
              <span style={{ flex: "none" }}>{ageText(channel.last_post_at)}</span>
            </div>
          </div>
        </li>
      ))}
    </ul>
  );
}

/** The old "Add New Group" form: a team is an open channel, a conversation group a private
 *  one. "Admin" makes the people picked admins of it too. */
function AddGroupDialog({ kind, onClose, onSaved }: { kind: "team" | "conversation"; onClose: () => void; onSaved: (channel: ChatChannel) => void }) {
  const { tenant } = useWorkspace();
  const client = useQueryClient();
  const toast = useClassicToast();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [find, setFind] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [admin, setAdmin] = useState(false);
  const [error, setError] = useState("");
  const people = useQuery({
    queryKey: ["classic", "chat-people", tenant.id],
    retry: false,
    staleTime: 5 * 60_000,
    queryFn: () => fetchChatPeople(tenant.id).then((found) => found.people),
  });
  const shown = (people.data ?? []).filter((person) => !find.trim() || person.name.toLowerCase().includes(find.trim().toLowerCase())).slice(0, 30);
  const save = useMutation({
    mutationFn: async () => {
      const channel = await createChannel(tenant.id, { name: name.trim(), topic: description.trim(), private: kind === "conversation", members: picked });
      if (admin) {
        for (const who of picked) await setMemberAdmin(tenant.id, channel.id, who, true);
      }
      return channel;
    },
    onSuccess: (channel) => {
      toast.success(kind === "team" ? "Team added." : "Conversation group added.");
      void client.invalidateQueries({ queryKey: ["classic", "chat-channels", tenant.id] });
      onSaved(channel);
    },
    onError: (failure) => toast.error(messageOf(failure)),
  });
  return (
    <Dialog
      title={kind === "team" ? "Add Team" : "Add Conversation Group"}
      onClose={onClose}
      actions={
        <>
          <button
            type="button"
            className="cc-btn cc-btn-accent"
            disabled={save.isPending}
            onClick={() => {
              if (!name.trim()) {
                setError("Group Name is Required");
                return;
              }
              setError("");
              save.mutate();
            }}
          >
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <div className="cc-form">
        <TextField label="Group Name" required value={name} error={error} maxLength={80} onChange={(event) => setName(event.target.value)} />
        <TextField label="Search Users" value={find} onChange={(event) => setFind(event.target.value)} />
      </div>
      <div role="group" aria-label="Users" style={{ maxHeight: 180, overflow: "auto", margin: "4px 0 8px" }}>
        {people.isPending ? <p className="cc-loading">Loading…</p> : null}
        {people.error ? <p role="alert">{messageOf(people.error)}</p> : null}
        {shown.map((person) => (
          <Checkbox
            key={person.user_id}
            label={person.name}
            checked={picked.includes(person.user_id)}
            onChange={(event) => setPicked(event.target.checked ? [...picked, person.user_id] : picked.filter((id) => id !== person.user_id))}
          />
        ))}
      </div>
      <TextArea label="Description" rows={3} value={description} maxLength={250} onChange={(event) => setDescription(event.target.value)} />
      <Checkbox label="Admin" checked={admin} onChange={(event) => setAdmin(event.target.checked)} />
    </Dialog>
  );
}

/** The old "Ad-Hoc Text" panel. A number with no patient can only be answered: it must have
 *  texted in within the last 30 days and not said STOP. To start with a new number, add it
 *  to a patient first. */
function AdHocTextDialog({ onClose }: { onClose: () => void }) {
  const { tenant } = useWorkspace();
  const client = useQueryClient();
  const toast = useClassicToast();
  const [number, setNumber] = useState("");
  const [body, setBody] = useState("");
  const digits = number.replace(/\D/g, "");
  const valid = digits.length === 10 || (digits.length === 11 && digits.startsWith("1"));
  const send = useMutation({
    mutationFn: () => sendNumberText(tenant.id, digits, body),
    onSuccess: () => {
      toast.success("Text sent.");
      void client.invalidateQueries({ queryKey: ["classic", "chat-messages", tenant.id] });
      onClose();
    },
    onError: (failure) => toast.error(messageOf(failure)),
  });
  return (
    <Dialog
      title="Conversation"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-accent" disabled={!valid || !body.trim() || send.isPending} onClick={() => send.mutate()}>
            Start Conversation
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <TextField
        label="Mobile No"
        required
        inputMode="tel"
        value={number}
        error={number && !valid ? "Enter a 10-digit number" : undefined}
        hint="A number with no patient can be answered for 30 days after it texted in. To text a new number, add it to a patient first."
        onChange={(event) => setNumber(event.target.value)}
      />
      <TextArea label="Message" required rows={3} value={body} maxLength={1600} onChange={(event) => setBody(event.target.value)} />
    </Dialog>
  );
}

/** The old "Patient Info" dialog: the patients this number belongs to, and Go to Patient. */
function PatientInfoDialog({ number, onClose }: { number: string; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const digits = number.replace(/\D/g, "").slice(-10);
  const [picked, setPicked] = useState("");
  const found = useQuery({
    queryKey: ["classic", "contacts-by-number", tenant.id, digits],
    retry: false,
    queryFn: () => fetchContacts(tenant.id, { q: digits, limit: 10 }),
  });
  const rows: Contact[] = found.data?.rows ?? [];
  const chosen = picked || rows[0]?.id || "";
  return (
    <Dialog
      title="Patient Info"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-accent" disabled={!chosen} onClick={() => void navigate(`/classic/dashboard/user/patientManagement/${chosen}`)}>
            Go to Patient
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      {found.isPending ? <p className="cc-loading">Loading…</p> : null}
      {found.error ? <p role="alert">{messageOf(found.error)}</p> : null}
      {!found.isPending && !rows.length ? <p>{phoneText(number)} is not linked with any patient.</p> : null}
      {rows.length ? (
        <>
          <p>{phoneText(number)} is linked with:</p>
          {rows.map((contact) => (
            <label key={contact.id} className="cc-check" style={{ display: "flex" }}>
              <input type="radio" name="patient" checked={chosen === contact.id} onChange={() => setPicked(contact.id)} />
              <span>{nameOf(contact)}</span>
            </label>
          ))}
        </>
      ) : null}
    </Dialog>
  );
}

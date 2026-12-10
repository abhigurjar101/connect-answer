import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router";

import { useWorkspace } from "../../../app/WorkspaceContext";
import { fetchPatientChatCounts, type PatientChatCount } from "../../../features/chat/api";
import { fetchMarks, fetchMessages, saveMark, type ConversationMark } from "../../../features/messaging/api";
import { fetchOrders } from "../../../features/orders/api";
import { messageOf } from "../../../lib/api";
import { useClassicAccess, useClassicHeader, useClassicToast } from "../../components";
import { BroadcastPanel } from "./BroadcastPanel";
import { ChatList, displayName, LIST_PAGE, markTarget, NO_FILTERS, noteCount, noteCountKey, type ListFilters } from "./ChatList";
import { useContacts } from "./common";
import { ConversationPanel, type ChatTab } from "./ConversationPanel";
import { conversationsOf, notResponded, type Conversation } from "./conversations";
import { PatientInfoPanel } from "./PatientInfoPanel";
import "./chatPortals.css";

/**
 * The old Patient Dashboard (`chat-dashboard`): the chat list on the left, the conversation
 * with its tabs in the middle and the patient's information on the right. The megaphone
 * switches the page to the Chat Broadcast.
 *
 * The old list came from the texting provider's conversations. The new API keeps every text
 * as a message, so the list is the newest 200 texts grouped by patient (or, for a number not
 * yet tied to a patient, by number). `?contact=<id>` opens that patient's conversation.
 * Each person's own marks (unread, archived, favourite) and the unread counts of the
 * patients' team and external chats come from the messaging and chat APIs.
 */

const SAVED_FILTERS = "classic.chatDashboard.filters";

function readSaved(): ListFilters {
  try {
    const raw = window.localStorage.getItem(SAVED_FILTERS);
    if (raw) return { ...NO_FILTERS, ...(JSON.parse(raw) as Partial<ListFilters>), search: "" };
  } catch {
    // no stored filters
  }
  return NO_FILTERS;
}

export function PatientDashboardPage() {
  const { tenant } = useWorkspace();
  const access = useClassicAccess();
  const toast = useClassicToast();
  const [params, setParams] = useSearchParams();
  const [filters, setFilters] = useState<ListFilters>(readSaved);
  const [page, setPage] = useState(1);
  const [selectedKey, setSelectedKey] = useState(() => (params.get("contact") ? `c:${params.get("contact")}` : ""));
  const [tab, setTab] = useState<ChatTab>("patient");
  const [infoOpen, setInfoOpen] = useState(true);
  const [broadcast, setBroadcast] = useState(params.get("view") === "broadcast");
  const canBroadcast = access.can("messaging.send");

  const header = useMemo(
    () => ({
      title: broadcast ? "Chat Broadcast" : "Patient Dashboard",
      actions: (
        <Link className="cc-btn" to="/classic/chat">
          Connect Us
        </Link>
      ),
    }),
    [broadcast],
  );
  useClassicHeader(header);

  const messages = useQuery({
    queryKey: ["classic", "chat-messages", tenant.id],
    retry: false,
    refetchInterval: 30_000,
    queryFn: () => fetchMessages(tenant.id, { limit: 200 }),
  });
  const all = useMemo(() => conversationsOf(messages.data?.rows ?? []), [messages.data]);
  const contacts = useContacts(all.map((conversation) => conversation.contactId));
  const queryClient = useQueryClient();
  const contactIds = useMemo(() => all.flatMap((conversation) => (conversation.contactId ? [conversation.contactId] : [])), [all]);
  const numbers = useMemo(() => all.flatMap((conversation) => (conversation.contactId ? [] : [conversation.address])), [all]);

  const marksKey = ["classic", "chat-marks", tenant.id, contactIds, numbers];
  const marksFound = useQuery({
    queryKey: marksKey,
    enabled: all.length > 0,
    retry: false,
    queryFn: () => fetchMarks(tenant.id, contactIds, numbers),
  });
  const marks = useMemo(() => {
    const map = new Map<string, ConversationMark>();
    for (const mark of marksFound.data ?? []) map.set(mark.contact_id ? `c:${mark.contact_id}` : `n:${mark.number}`, mark);
    return map;
  }, [marksFound.data]);

  const countsFound = useQuery({
    queryKey: ["classic", "chat-patient-counts", tenant.id, contactIds],
    enabled: contactIds.length > 0,
    retry: false,
    refetchInterval: 30_000,
    queryFn: () => fetchPatientChatCounts(tenant.id, contactIds.slice(0, 200)),
  });
  const counts = useMemo(() => new Map<string, PatientChatCount>((countsFound.data ?? []).map((count) => [count.contact_id, count])), [countsFound.data]);

  const noteCounts = useQueries({
    queries: contactIds.map((id) => ({
      queryKey: noteCountKey(tenant.id, id),
      enabled: filters.sortBy === "notes",
      staleTime: 60_000,
      retry: false,
      queryFn: () => noteCount(tenant.id, id),
    })),
  });
  const noteKey = noteCounts.map((found) => found.data ?? 0).join(",");
  const notesOf = useMemo(() => {
    const values = noteKey.split(",");
    return new Map<string, number>(contactIds.map((id, index) => [id, Number(values[index] ?? 0) || 0]));
  }, [contactIds, noteKey]);

  const orderFilters = filters.orders;
  const orderPatients = useQuery({
    queryKey: ["classic", "chat-order-patients", tenant.id, orderFilters],
    enabled: Boolean(orderFilters),
    retry: false,
    queryFn: () =>
      fetchOrders(tenant.id, {
        order_type: orderFilters?.orderType || undefined,
        status: orderFilters?.status || undefined,
        branch_id: orderFilters?.branch || undefined,
        assignee_id: orderFilters?.assignee || undefined,
        limit: 200,
      }).then((found) => new Set(found.rows.map((order) => order.contact_id))),
  });

  const onMark = (conversation: Conversation, change: { unread?: boolean; archived?: boolean; favourite?: boolean }) => {
    saveMark(tenant.id, markTarget(conversation), change)
      .then(() => queryClient.invalidateQueries({ queryKey: ["classic", "chat-marks", tenant.id] }))
      .catch((error: unknown) => toast.error(messageOf(error)));
  };

  const listed = useMemo(() => {
    const kind = all.filter(
      (conversation) =>
        Boolean(conversation.contactId) === filters.registered &&
        Boolean(marks.get(conversation.key)?.archived) === filters.archived &&
        (!orderFilters || (conversation.contactId !== null && Boolean(orderPatients.data?.has(conversation.contactId)))),
    );
    const text = filters.search.trim().toLowerCase();
    const found = text
      ? kind.filter((conversation) =>
          [displayName(conversation, contacts), conversation.address, conversation.last.body].some((value) => value.toLowerCase().includes(text)),
        )
      : kind;
    const waiting = notResponded(found, filters.notResponded);
    const unreadOf = (conversation: Conversation): number => {
      const id = conversation.contactId ?? "";
      if (filters.sortBy === "patient") return conversation.waiting + (marks.get(conversation.key)?.unread ? 1 : 0);
      if (filters.sortBy === "team") return counts.get(id)?.team ?? 0;
      if (filters.sortBy === "external") return counts.get(id)?.external ?? 0;
      if (filters.sortBy === "notes") return notesOf.get(id) ?? 0;
      return 0;
    };
    const sorted = filters.sortBy ? [...waiting].sort((a, b) => unreadOf(b) - unreadOf(a)) : waiting;
    // Favourites stay on top, in the order otherwise chosen.
    return [...sorted].sort((a, b) => Number(Boolean(marks.get(b.key)?.favourite)) - Number(Boolean(marks.get(a.key)?.favourite)));
  }, [all, contacts, filters, marks, counts, notesOf, orderFilters, orderPatients.data]);

  useEffect(() => setPage(1), [filters]);

  const rows = listed.slice((page - 1) * LIST_PAGE, page * LIST_PAGE);
  const selected: Conversation | null = useMemo(
    () =>
      all.find((conversation) => conversation.key === selectedKey) ??
      (selectedKey.startsWith("c:")
        ? {
            key: selectedKey,
            contactId: selectedKey.slice(2),
            address: "",
            last: { body: "" } as Conversation["last"],
            count: 0,
            waiting: 0,
            waitingSince: null,
          }
        : null),
    [all, selectedKey],
  );
  const contact = selected?.contactId ? contacts.get(selected.contactId) : undefined;
  // A patient opened by link who has no texts yet still loads.
  const linked = useContacts(selected?.contactId && !contact ? [selected.contactId] : []);
  const shownContact = contact ?? (selected?.contactId ? linked.get(selected.contactId) : undefined);
  const unregisteredTexts = useMemo(
    () => (selected && !selected.contactId ? (messages.data?.rows ?? []).filter((message) => !message.contact_id && message.address === selected.address) : []),
    [messages.data, selected],
  );

  if (broadcast && canBroadcast) {
    return <BroadcastPanel onClose={() => setBroadcast(false)} />;
  }

  return (
    <div className="cp-dashboard">
      <ChatList
        rows={rows}
        total={listed.length}
        page={page}
        onPage={setPage}
        contacts={contacts}
        counts={counts}
        marks={marks}
        onMark={onMark}
        selectedKey={selectedKey}
        onSelect={(conversation) => {
          setSelectedKey(conversation.key);
          if (marks.get(conversation.key)?.unread) onMark(conversation, { unread: false });
          if (params.get("contact")) setParams({}, { replace: true });
        }}
        filters={filters}
        onFilters={setFilters}
        onSaveFilters={() => {
          try {
            window.localStorage.setItem(SAVED_FILTERS, JSON.stringify({
                registered: filters.registered,
                notResponded: filters.notResponded,
                sortBy: filters.sortBy,
                archived: filters.archived,
                orders: filters.orders,
              }));
            toast.success("Filter setting saved successfully.");
          } catch {
            toast.error("The filter setting could not be saved in this browser.");
          }
        }}
        onClearFilters={() => {
          try {
            window.localStorage.removeItem(SAVED_FILTERS);
          } catch {
            // nothing stored
          }
          setFilters(NO_FILTERS);
        }}
        onBroadcast={() => setBroadcast(true)}
        canBroadcast={canBroadcast}
        loading={messages.isPending || (Boolean(orderFilters) && orderPatients.isPending)}
        error={messages.error ? messageOf(messages.error) : orderPatients.error ? messageOf(orderPatients.error) : ""}
      />
      <ConversationPanel
        conversation={selected}
        contact={shownContact}
        unregisteredTexts={unregisteredTexts}
        tab={tab}
        onTab={setTab}
        onToggleInfo={() => setInfoOpen(!infoOpen)}
      />
      {infoOpen && shownContact ? <PatientInfoPanel contact={shownContact} onClose={() => setInfoOpen(false)} /> : null}
    </div>
  );
}

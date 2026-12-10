import { useQuery } from "@tanstack/react-query";
import {
  Archive,
  ArchiveRestore,
  BellRing,
  Check,
  ChevronLeft,
  ChevronRight,
  Eye,
  EyeOff,
  Megaphone,
  MessagesSquare,
  MoreHorizontal,
  NotebookPen,
  RefreshCw,
  Search,
  Settings,
  SlidersHorizontal,
  Star,
  TriangleAlert,
  UserCheck,
  UserX,
  Users,
} from "lucide-react";
import { useState } from "react";

import { useWorkspace } from "../../../app/WorkspaceContext";
import type { PatientChatCount } from "../../../features/chat/api";
import type { Contact } from "../../../features/contacts/api";
import type { ConversationMark } from "../../../features/messaging/api";
import { STATUS_LABEL, STATUSES } from "../../../features/orders/api";
import { fetchNotes } from "../../../features/workqueue/api";
import { Checkbox, Dialog, SelectField } from "../../components";
import { ageText, Avatar, contactName, DropMenu, listOptions, phoneText, useBranches, usePeople, useReferenceLists } from "./common";
import { lastAt, type Conversation, type NotResponded } from "./conversations";

/** The left pane of the old Patient Dashboard: "Chat", its filter buttons, search and the list. */

export const LIST_PAGE = 25;

/** "Sort By Unread": which unread count comes first. */
export type SortBy = "" | "patient" | "team" | "external" | "notes";

/** The old "Order filters": only the patients with an order that fits. */
export interface OrderFilters {
  orderType: string;
  status: string;
  branch: string;
  assignee: string;
}

export const NO_ORDER_FILTERS: OrderFilters = { orderType: "", status: "", branch: "", assignee: "" };

export interface ListFilters {
  registered: boolean;
  notResponded: NotResponded;
  search: string;
  sortBy: SortBy;
  /** Show the archived conversations instead of the others. */
  archived: boolean;
  orders: OrderFilters | null;
}

export const NO_FILTERS: ListFilters = { registered: true, notResponded: "", search: "", sortBy: "", archived: false, orders: null };

export function displayName(conversation: Conversation, contacts: Map<string, Contact>): string {
  if (!conversation.contactId) return phoneText(conversation.address) || "Unknown number";
  return contactName(contacts.get(conversation.contactId), phoneText(conversation.address) || "Patient");
}

/** A conversation's mark target: the patient, or the number. */
export const markTarget = (conversation: Conversation) =>
  conversation.contactId ? { contact_id: conversation.contactId, number: "" } : { contact_id: null, number: conversation.address };

const SORTS: { id: Exclude<SortBy, "">; label: string }[] = [
  { id: "patient", label: "Patient Conv" },
  { id: "team", label: "My Team" },
  { id: "external", label: "External" },
  { id: "notes", label: "Note" },
];

export function ChatList({
  rows,
  total,
  page,
  onPage,
  contacts,
  counts,
  marks,
  onMark,
  selectedKey,
  onSelect,
  filters,
  onFilters,
  onSaveFilters,
  onClearFilters,
  onBroadcast,
  canBroadcast,
  loading,
  error,
}: {
  rows: Conversation[];
  total: number;
  page: number;
  onPage: (page: number) => void;
  contacts: Map<string, Contact>;
  /** Unread in each patient's team and external conversations, by contact id. */
  counts: Map<string, PatientChatCount>;
  /** The person's own marks, by conversation key. */
  marks: Map<string, ConversationMark>;
  onMark: (conversation: Conversation, change: { unread?: boolean; archived?: boolean; favourite?: boolean }) => void;
  selectedKey: string;
  onSelect: (conversation: Conversation) => void;
  filters: ListFilters;
  onFilters: (filters: ListFilters) => void;
  onSaveFilters: () => void;
  onClearFilters: () => void;
  onBroadcast: () => void;
  canBroadcast: boolean;
  loading: boolean;
  error: string;
}) {
  const [orderDialog, setOrderDialog] = useState(false);
  const pages = Math.max(1, Math.ceil(total / LIST_PAGE));
  const set = (change: Partial<ListFilters>) => onFilters({ ...filters, ...change });

  return (
    <aside className="cp-list" aria-label="Chat list">
      <div className="cp-list-head">
        <div className="cp-list-title">
          <h2>Chat</h2>
          <DropMenu
            label="Sort By Unread"
            header="Sort By Unread"
            align="left"
            trigger={<BellRing size={14} aria-hidden className={filters.sortBy ? "cp-waiting" : undefined} />}
            items={SORTS.map((sort) => ({
              label: sort.label,
              active: filters.sortBy === sort.id,
              hidden: !filters.registered && sort.id !== "patient",
              onClick: () => set({ sortBy: filters.sortBy === sort.id ? "" : sort.id }),
            }))}
          />
          <span className="cp-toggles">
            <button
              type="button"
              className={`cp-icon-btn${filters.registered ? "" : " cp-on"}`}
              aria-pressed={!filters.registered}
              title={filters.registered ? "Registered Patient" : "Unregistered Patient"}
              aria-label={filters.registered ? "Show unregistered patients" : "Show registered patients"}
              onClick={() => set({ registered: !filters.registered })}
            >
              {filters.registered ? <UserCheck size={16} aria-hidden /> : <UserX size={16} aria-hidden />}
            </button>
            <DropMenu
              label="Not Responded"
              trigger={<TriangleAlert size={16} aria-hidden className={filters.notResponded ? "cp-waiting" : undefined} />}
              items={[
                {
                  label: "Oldest Not Responded",
                  active: filters.notResponded === "oldest",
                  onClick: () => set({ notResponded: filters.notResponded === "oldest" ? "" : "oldest" }),
                },
                {
                  label: "Newest Not Responded",
                  active: filters.notResponded === "newest",
                  onClick: () => set({ notResponded: filters.notResponded === "newest" ? "" : "newest" }),
                },
              ]}
            />
            <DropMenu
              label="Filter Setting"
              trigger={<Settings size={16} aria-hidden />}
              items={[
                { label: "Save Filter Setting", icon: <Check size={16} aria-hidden />, onClick: onSaveFilters },
                { label: "Clear All Filter", icon: <RefreshCw size={16} aria-hidden />, onClick: onClearFilters },
              ]}
            />
          </span>
        </div>
        <div className="cp-search">
          <label className="cp-search-box">
            <input
              aria-label="Search"
              placeholder="Search"
              value={filters.search}
              disabled={loading}
              onChange={(event) => set({ search: event.target.value })}
            />
            <Search size={16} aria-hidden />
          </label>
          <DropMenu
            label="Filter"
            trigger={<SlidersHorizontal size={16} aria-hidden className={filters.orders ? "cp-waiting" : undefined} />}
            items={[
              { label: "Order filters", active: Boolean(filters.orders), onClick: () => setOrderDialog(true) },
              { label: "Clear order filters", hidden: !filters.orders, onClick: () => set({ orders: null }) },
            ]}
          />
          {canBroadcast ? (
            <button type="button" className="cp-icon-btn" title="Chat Broadcast" aria-label="Chat Broadcast" onClick={onBroadcast}>
              <Megaphone size={16} aria-hidden />
            </button>
          ) : null}
        </div>
      </div>

      <ul className="cp-rows">
        {loading ? <li className="cc-loading cp-row">Loading…</li> : null}
        {error ? (
          <li className="cp-row" role="alert">
            {error}
          </li>
        ) : null}
        {!loading && !error && rows.length === 0 ? <li className="cp-nodata">No data found to display.</li> : null}
        {rows.map((conversation) => {
          const name = displayName(conversation, contacts);
          const contact = conversation.contactId ? contacts.get(conversation.contactId) : undefined;
          const active = conversation.key === selectedKey;
          const mark = marks.get(conversation.key);
          return (
            <li
              key={conversation.key}
              className={`cp-row${active ? " cp-active" : ""}`}
              aria-current={active ? "true" : undefined}
              tabIndex={0}
              onClick={() => onSelect(conversation)}
              onKeyDown={(event) => {
                if (event.key === "Enter") onSelect(conversation);
              }}
            >
              <Avatar name={conversation.contactId ? name : "#"} dnd={contact?.do_not_contact} count={conversation.waiting || undefined} />
              <div className="cp-row-main">
                <div className="cp-row-name">
                  <span className="cp-ellipsis" title={name} style={mark?.unread ? { fontWeight: 700 } : undefined}>
                    {name}
                  </span>
                  {mark?.favourite ? <Star size={12} aria-label="Favourite" className="cp-waiting" /> : null}
                  {mark?.unread ? <span className="cp-waiting">Unread</span> : null}
                </div>
                <div className="cp-row-line">
                  <span className="cp-ellipsis" title={conversation.last.body}>
                    {conversation.last.body}
                  </span>
                  <span style={{ flex: "none" }}>{ageText(lastAt(conversation))}</span>
                </div>
                {conversation.contactId ? <RowCounts contactId={conversation.contactId} count={counts.get(conversation.contactId)} /> : null}
              </div>
              <DropMenu
                label={`Actions for ${name}`}
                trigger={<MoreHorizontal size={18} aria-hidden />}
                items={[
                  mark?.unread
                    ? { label: "Mark as Read", icon: <Eye size={16} aria-hidden />, onClick: () => onMark(conversation, { unread: false }) }
                    : { label: "Mark as Unread", icon: <EyeOff size={16} aria-hidden />, onClick: () => onMark(conversation, { unread: true }) },
                  mark?.archived
                    ? { label: "Unarchive", icon: <ArchiveRestore size={16} aria-hidden />, onClick: () => onMark(conversation, { archived: false }) }
                    : { label: "Mark as Archive", icon: <Archive size={16} aria-hidden />, onClick: () => onMark(conversation, { archived: true }) },
                  mark?.favourite
                    ? { label: "Remove favourite", icon: <Star size={16} aria-hidden />, onClick: () => onMark(conversation, { favourite: false }) }
                    : { label: "Mark as favourite", icon: <Star size={16} aria-hidden />, onClick: () => onMark(conversation, { favourite: true }) },
                ]}
              />
            </li>
          );
        })}
      </ul>

      <div className="cp-paging">
        <button type="button" className="cp-icon-btn" aria-label="Previous page" disabled={page <= 1} onClick={() => onPage(page - 1)}>
          <ChevronLeft size={16} aria-hidden />
        </button>
        <span>
          Page {Math.min(page, pages)} of {pages}
        </span>
        <button type="button" className="cp-icon-btn" aria-label="Next page" disabled={page >= pages} onClick={() => onPage(page + 1)}>
          <ChevronRight size={16} aria-hidden />
        </button>
        <Checkbox label="Show Archived" checked={filters.archived} onChange={(event) => set({ archived: event.target.checked })} />
      </div>
      {orderDialog ? (
        <OrderFiltersDialog
          start={filters.orders ?? NO_ORDER_FILTERS}
          onApply={(orders) => {
            set({ orders });
            setOrderDialog(false);
          }}
          onClose={() => setOrderDialog(false)}
        />
      ) : null}
    </aside>
  );
}

/** A patient's unread team and external messages, and their notes. */
function RowCounts({ contactId, count }: { contactId: string; count: PatientChatCount | undefined }) {
  const notes = useNoteCount(contactId);
  return (
    <div className="cp-counts">
      <span className="cp-count" title="My Team (unread)">
        <Users size={10} aria-hidden /> {count?.team ?? 0}
      </span>
      <span className="cp-count" title="External (unread)">
        <MessagesSquare size={10} aria-hidden /> {count?.external ?? 0}
      </span>
      <span className="cp-count" title="Notes">
        <NotebookPen size={10} aria-hidden /> {notes ?? 0}
      </span>
    </div>
  );
}

/** How many notes the patient has; shared with the "Note" sort. */
export function useNoteCount(contactId: string, enabled = true): number | undefined {
  const { tenant } = useWorkspace();
  const found = useQuery({
    queryKey: noteCountKey(tenant.id, contactId),
    enabled,
    staleTime: 60_000,
    retry: false,
    queryFn: () => noteCount(tenant.id, contactId),
  });
  return found.data;
}

export const noteCountKey = (tenantId: string, contactId: string) => ["classic", "chat-note-count", tenantId, contactId];

export const noteCount = (tenantId: string, contactId: string) =>
  fetchNotes(tenantId, { record_type: "contact", record_id: contactId, limit: 1 })
    .then((found) => found.total)
    .catch(() => 0);

function OrderFiltersDialog({ start, onApply, onClose }: { start: OrderFilters; onApply: (filters: OrderFilters | null) => void; onClose: () => void }) {
  const lists = useReferenceLists();
  const branches = useBranches();
  const people = usePeople();
  const [form, setForm] = useState<OrderFilters>(start);
  const empty = !form.orderType && !form.status && !form.branch && !form.assignee;
  return (
    <Dialog
      title="Order filters"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-accent" onClick={() => onApply(empty ? null : form)}>
            Apply
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => onApply(null)}>
            Clear
          </button>
        </>
      }
    >
      <p>Show only the patients with an order that fits.</p>
      <div className="cc-form">
        <SelectField
          label="Order Type"
          placeholder="Select"
          options={listOptions(lists, "order_type", "orders")}
          value={form.orderType}
          onChange={(event) => setForm({ ...form, orderType: event.target.value })}
        />
        <SelectField
          label="Workflow Status"
          placeholder="Select"
          options={STATUSES.map((status) => ({ value: status, label: STATUS_LABEL[status] ?? status }))}
          value={form.status}
          onChange={(event) => setForm({ ...form, status: event.target.value })}
        />
        <SelectField
          label="Branch Office"
          placeholder="Select"
          options={branches.map((branch) => ({ value: branch.id, label: branch.name }))}
          value={form.branch}
          onChange={(event) => setForm({ ...form, branch: event.target.value })}
        />
        <SelectField
          label="Order Assign To"
          placeholder="Select"
          options={people.map((person) => ({ value: person.user_id, label: person.full_name || person.email }))}
          value={form.assignee}
          onChange={(event) => setForm({ ...form, assignee: event.target.value })}
        />
      </div>
    </Dialog>
  );
}

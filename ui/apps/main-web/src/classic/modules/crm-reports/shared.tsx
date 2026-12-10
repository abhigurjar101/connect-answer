import { useQuery } from "@tanstack/react-query";
import { ClipboardList } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router";

import { useWorkspace } from "../../../app/WorkspaceContext";
import { fetchAccounts, type Account } from "../../../features/crm/api";
import {
  fetchPeople as fetchDirectoryPeople,
  fetchPlaces,
  type Person,
  type Place,
} from "../../../features/directory/api";
import { fetchReferenceLists, type Lists } from "../../../features/records/lists";
import { fetchPeople } from "../../../features/workspace/api";
import "./crm-reports.css";

/** Pieces the Mail, Report and CRM screens share. */

export const CRM = "/classic/crm/crmDashboard";

/** The organization's members (owner, assignee, rep), with a name lookup. Empty when the
 *  person may not list people; names then read "A team member". */
export function useMembers() {
  const { tenant } = useWorkspace();
  const people = useQuery({
    queryKey: ["classic", "crm-reports", "members", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: () =>
      fetchPeople(tenant.id).catch(() => ({ members: [], invitations: [] })),
  });
  const members = people.data?.members ?? [];
  const options = members.map((member) => ({
    value: member.user_id,
    label: member.full_name || member.email,
  }));
  const name = (id: string | null | undefined): string => {
    if (!id) return "";
    const found = members.find((member) => member.user_id === id);
    return found ? found.full_name || found.email : "A team member";
  };
  return { options, name };
}

/** Every CRM account (referral source), up to the route's page size. */
export function useAllAccounts() {
  const { tenant } = useWorkspace();
  return useQuery({
    queryKey: ["classic", "crm-reports", "accounts", tenant.id],
    staleTime: 60_000,
    retry: false,
    queryFn: () => fetchAccounts(tenant.id, { limit: 200 }),
  });
}

/** The directory people and places, to show NPI, phone and address beside an account. */
export function useDirectory() {
  const { tenant } = useWorkspace();
  const people = useQuery({
    queryKey: ["classic", "crm-reports", "directory-people", tenant.id],
    staleTime: 60_000,
    retry: false,
    queryFn: () =>
      fetchDirectoryPeople(tenant.id, { limit: 200 }).catch(() => ({
        rows: [] as Person[],
        total: 0,
      })),
  });
  const places = useQuery({
    queryKey: ["classic", "crm-reports", "directory-places", tenant.id],
    staleTime: 60_000,
    retry: false,
    queryFn: () =>
      fetchPlaces(tenant.id, { limit: 200 }).catch(() => ({
        rows: [] as Place[],
        total: 0,
      })),
  });
  const person = new Map((people.data?.rows ?? []).map((row) => [row.id, row]));
  const place = new Map((places.data?.rows ?? []).map((row) => [row.id, row]));
  return {
    places: places.data?.rows ?? [],
    record: (
      account: Pick<Account, "directory_kind" | "directory_id">,
    ): Person | Place | undefined =>
      account.directory_kind === "person"
        ? person.get(account.directory_id)
        : place.get(account.directory_id),
  };
}

/** The reference lists (prefix, rule group, contact preference, facility type...). Empty
 *  when they do not load; a picker then offers nothing but what is saved. */
export function useLists(): Lists {
  const { tenant } = useWorkspace();
  const lists = useQuery({
    queryKey: ["classic", "crm-reports", "lists", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: async () => {
      try {
        return await fetchReferenceLists(tenant.id);
      } catch {
        return [] as Lists;
      }
    },
  });
  return lists.data ?? [];
}

/** A list's choices, with the saved code kept even when the list no longer offers it. */
export function listChoices(
  lists: Lists,
  key: string,
  saved?: string | null,
  by: "code" | "label" = "code",
): { value: string; label: string }[] {
  const list = lists.find((item) => item.key === key);
  const found = (list?.options ?? [])
    .filter((option) => option.active !== false || option.code === saved)
    .map((option) => ({
      value: by === "code" ? option.code : option.label,
      label: option.label,
    }));
  if (saved && !found.some((option) => option.value === saved))
    found.push({ value: saved, label: saved });
  return found;
}

/** "City, ST 12345" for a directory record. */
export const placeText = (
  record:
    { line1?: string; city?: string; state?: string; zip?: string } | undefined,
) =>
  record
    ? [
        record.line1,
        [record.city, [record.state, record.zip].filter(Boolean).join(" ")]
          .filter(Boolean)
          .join(", "),
      ]
        .filter(Boolean)
        .join(", ")
    : "";

/** "(555) 010-2000" from digits; other text as it is. */
export function phoneText(value: string | undefined | null): string {
  const digits = (value ?? "").replace(/\D/g, "");
  if (digits.length === 10)
    return `(${digits.slice(0, 3)}) ${digits.slice(3, 6)}-${digits.slice(6)}`;
  return value ?? "";
}

/** "12/03/2026" from an ISO date or date-time. */
export function dateText(value: string | null | undefined): string {
  if (!value) return "";
  const [year, month, day] = value.slice(0, 10).split("-");
  return year && month && day ? `${month}/${day}/${year}` : value;
}

/** "12/03/2026 09:30 AM" from an ISO date-time. */
export function dateTimeText(value: string | null | undefined): string {
  if (!value) return "";
  const when = new Date(value);
  if (Number.isNaN(when.getTime())) return value;
  const time = when.toLocaleTimeString("en-US", {
    hour: "2-digit",
    minute: "2-digit",
  });
  return `${dateText(when.toISOString())} ${time}`;
}

/** The old "no data" panel. */
export function NoData({ text, icon }: { text: string; icon?: ReactNode }) {
  return (
    <div className="cr-nodata" role="status">
      {icon ?? <ClipboardList size={40} aria-hidden />}
      <span>{text}</span>
    </div>
  );
}

/** A title bar icon button: a link with a tooltip and an optional count badge. */
export function HeadIcon({
  to,
  label,
  icon,
  count,
}: {
  to: string;
  label: string;
  icon: ReactNode;
  count?: number;
}) {
  return (
    <Link
      className="cr-head-icon"
      to={to}
      title={label}
      aria-label={count === undefined ? label : `${label}: ${count}`}
    >
      {icon}
      {count ? <span className="cr-count">{count}</span> : null}
    </Link>
  );
}

export interface MenuEntry {
  label: string;
  to?: string;
  onClick?: () => void;
  icon?: ReactNode;
}

/** A title bar button that opens a small menu (the old "Create" menu). */
export function HeadMenu({
  label,
  icon,
  entries,
}: {
  label: string;
  icon: ReactNode;
  entries: MenuEntry[];
}) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (event: MouseEvent) => {
      if (!box.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open]);
  if (!entries.length) return null;
  return (
    <div className="cr-dropdown" ref={box}>
      <button
        type="button"
        className="cr-head-icon"
        title={label}
        aria-label={label}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        {icon}
      </button>
      {open ? (
        <div className="cc-menu" role="menu" aria-label={label}>
          {entries.map((entry) =>
            entry.to ? (
              <Link
                key={entry.label}
                role="menuitem"
                className="cc-menu-item"
                to={entry.to}
                onClick={() => setOpen(false)}
              >
                {entry.icon}
                <span>{entry.label}</span>
              </Link>
            ) : (
              <button
                key={entry.label}
                type="button"
                role="menuitem"
                className="cc-menu-item"
                onClick={() => {
                  setOpen(false);
                  entry.onClick?.();
                }}
              >
                {entry.icon}
                <span>{entry.label}</span>
              </button>
            ),
          )}
        </div>
      ) : null}
    </div>
  );
}

/** A white panel with a blue title row, the old expansion panels. */
export function Panel({
  title,
  icon,
  actions,
  children,
}: {
  title?: string;
  icon?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="cr-panel" aria-label={title}>
      {title ? (
        <div className="cr-panel-title">
          {icon}
          <span>{title}</span>
          <span className="cr-space" />
          {actions}
        </div>
      ) : null}
      {children}
    </section>
  );
}

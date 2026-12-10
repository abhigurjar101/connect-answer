import { getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet, type ReferenceList } from "@connect/api-contracts";
import { useQueries, useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { useWorkspace } from "../../../app/WorkspaceContext";
import { fetchContact, nameOf, type Contact } from "../../../features/contacts/api";
import { fetchBranches, fetchPeople, type Branch, type Member } from "../../../features/workspace/api";

/** Small pieces the chat and portal screens share: names, dates, menus, a stepper. */

/** "Avery Example" -> "AE"; a phone number -> "#". */
export function initials(name: string): string {
  const words = name.trim().split(/\s+/).filter((word) => /[a-z]/i.test(word));
  if (!words.length) return "#";
  const first = words[0]?.[0] ?? "";
  const last = words.length > 1 ? (words[words.length - 1]?.[0] ?? "") : "";
  return (first + last).toUpperCase();
}

/** "+15551234567" or "5551234567" -> "(555) 123-4567". Anything else is left as it is. */
export function phoneText(value: string | null | undefined): string {
  if (!value) return "";
  const digits = value.replace(/\D/g, "");
  const ten = digits.length === 11 && digits.startsWith("1") ? digits.slice(1) : digits;
  if (ten.length !== 10) return value;
  return `(${ten.slice(0, 3)}) ${ten.slice(3, 6)}-${ten.slice(6)}`;
}

/** mm/dd/yyyy from an ISO date or date-time. */
export function dateText(value: string | null | undefined): string {
  if (!value) return "";
  const day = /^\d{4}-\d{2}-\d{2}$/.test(value) ? new Date(`${value}T00:00:00`) : new Date(value);
  if (Number.isNaN(day.getTime())) return value;
  return day.toLocaleDateString("en-US", { month: "2-digit", day: "2-digit", year: "numeric" });
}

export function dateTimeText(value: string | null | undefined): string {
  if (!value) return "";
  const when = new Date(value);
  if (Number.isNaN(when.getTime())) return value;
  return `${dateText(value)} ${when.toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit" })}`;
}

/** The old list's age: "Just now", "5m", "3h", "Yesterday", else the date. */
export function ageText(value: string | null | undefined, now = new Date()): string {
  if (!value) return "";
  const when = new Date(value);
  if (Number.isNaN(when.getTime())) return "";
  const minutes = Math.floor((now.getTime() - when.getTime()) / 60_000);
  if (minutes < 1) return "Just now";
  if (minutes < 60) return `${minutes}m`;
  if (minutes < 24 * 60 && when.getDate() === now.getDate()) return `${Math.floor(minutes / 60)}h`;
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  if (when.toDateString() === yesterday.toDateString()) return "Yesterday";
  return when.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

export const GENDER: Record<string, string> = { male: "Male", female: "Female", other: "Other", unknown: "Unknown", M: "Male", F: "Female" };

/** Contacts by id, each loaded once and cached. Unknown or refused ids are left out. */
export function useContacts(ids: (string | null | undefined)[]): Map<string, Contact> {
  const { tenant } = useWorkspace();
  const unique = [...new Set(ids.filter((id): id is string => Boolean(id)))];
  const found = useQueries({
    queries: unique.map((id) => ({
      queryKey: ["classic", "contact", tenant.id, id],
      staleTime: 60_000,
      retry: false,
      queryFn: () => fetchContact(tenant.id, id).catch(() => null),
    })),
  });
  const map = new Map<string, Contact>();
  for (const result of found) {
    if (result.data) map.set(result.data.id, result.data);
  }
  return map;
}

export function contactName(contact: Contact | undefined, fallback = "Patient"): string {
  return contact ? nameOf(contact) || fallback : fallback;
}

/** The organization's branches; empty when the person may not read them. */
export function useBranches(): Branch[] {
  const { tenant } = useWorkspace();
  const branches = useQuery({
    queryKey: ["classic", "branches", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: () => fetchBranches(tenant.id).catch(() => [] as Branch[]),
  });
  return branches.data ?? [];
}

/** The organization's people; empty when the person may not read them. */
export function usePeople(): Member[] {
  const { tenant } = useWorkspace();
  const people = useQuery({
    queryKey: ["classic", "people", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: () => fetchPeople(tenant.id).then((found) => found.members).catch(() => [] as Member[]),
  });
  return people.data ?? [];
}

/** The organization's lists of values (order types, document types...); empty when they do not load. */
export function useReferenceLists(): ReferenceList[] {
  const { tenant } = useWorkspace();
  const lists = useQuery({
    queryKey: ["classic", "reference-lists", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: () =>
      getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet(tenant.id)
        .then((found) => found.lists)
        .catch(() => [] as ReferenceList[]),
  });
  return lists.data ?? [];
}

function listOf(lists: ReferenceList[], key: string, owner?: string) {
  return lists.find((list) => list.key === key && (!owner || list.owner === owner)) ?? lists.find((list) => list.key === key);
}

export function listOptions(lists: ReferenceList[], key: string, owner?: string): { value: string; label: string }[] {
  return (listOf(lists, key, owner)?.options ?? []).filter((option) => option.active !== false).map((option) => ({ value: option.code, label: option.label }));
}

export function listLabel(lists: ReferenceList[], key: string, code: string | null | undefined, owner?: string): string {
  if (!code) return "";
  return listOf(lists, key, owner)?.options.find((option) => option.code === code)?.label ?? code;
}

export function Avatar({ name, size = 36, dnd, count }: { name: string; size?: number; dnd?: boolean; count?: number }) {
  return (
    <span className={`cp-avatar${dnd ? " cp-dnd" : ""}`} style={{ width: size, height: size }} aria-hidden title={dnd ? "DND Active" : undefined}>
      {count ? <span className="cp-counter">{count}</span> : null}
      {initials(name)}
    </span>
  );
}

export interface MenuEntry {
  label: string;
  icon?: ReactNode;
  onClick?: () => void;
  disabled?: boolean;
  active?: boolean;
  hidden?: boolean;
}

/** The old mat-menu: a trigger and a dropdown list of items. */
export function DropMenu({ label, trigger, items, header, align = "right" }: { label: string; trigger: ReactNode; items: MenuEntry[]; header?: string; align?: "left" | "right" }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent) => {
      if (box.current && !box.current.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);
  return (
    <span className="cp-dropmenu" ref={box} onClick={(event) => event.stopPropagation()}>
      <button type="button" className="cp-icon-btn" aria-label={label} title={label} aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)}>
        {trigger}
      </button>
      {open ? (
        <div className="cp-menu" role="menu" aria-label={label} style={align === "left" ? { left: 0 } : { right: 0 }}>
          {header ? <div className="cp-menu-head">{header}</div> : null}
          {items
            .filter((item) => !item.hidden)
            .map((item) => (
              <button
                key={item.label}
                type="button"
                role="menuitem"
                className={`cp-menu-item${item.active ? " cp-active" : ""}`}
                disabled={item.disabled}
                onClick={() => {
                  setOpen(false);
                  item.onClick?.();
                }}
              >
                {item.icon}
                <span>{item.label}</span>
              </button>
            ))}
        </div>
      ) : null}
    </span>
  );
}

/** The old horizontal stepper: numbered step headers, the current step's content below. */
export function Stepper({ steps, current, onSelect }: { steps: { label: string; done?: boolean }[]; current: number; onSelect?: (index: number) => void }) {
  return (
    <ol className="cp-stepper" aria-label="Steps">
      {steps.map((step, index) => (
        <li key={step.label} className={index === current ? "cp-step cp-step-on" : step.done ? "cp-step cp-step-done" : "cp-step"} aria-current={index === current ? "step" : undefined}>
          <button type="button" disabled={!onSelect} onClick={() => onSelect?.(index)}>
            <span className="cp-step-dot">{index + 1}</span>
            <span>{step.label}</span>
          </button>
          {index < steps.length - 1 ? <span className="cp-step-line" aria-hidden /> : null}
        </li>
      ))}
    </ol>
  );
}

/** The old "no data" picture with a line of text. */
export function NoData({ text, children }: { text: string; children?: ReactNode }) {
  return (
    <div className="cp-nodata">
      <span className="cp-nodata-art" aria-hidden />
      <p>{text}</p>
      {children}
    </div>
  );
}

import { useQueries, useQuery } from "@tanstack/react-query";
import { useMemo } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchContact, type Contact } from "../../../../features/contacts/api";
import { fetchLists } from "../../../../features/intake/api";
import { fetchBranches, fetchPeople } from "../../../../features/workspace/api";
import type { Option } from "../../../components";

/**
 * The lookups the old screens filled their dropdowns and grid columns from: the
 * organization's people (Assigned To, Created By), branches, and patient names for rows
 * that carry only a contact id. A lookup the person may not read comes back empty; the
 * column then shows the id's absence rather than failing the page.
 */

export function usePeople() {
  const { tenant } = useWorkspace();
  const people = useQuery({
    queryKey: ["classic", "po", "people", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: async () => {
      try {
        return (await fetchPeople(tenant.id)).members;
      } catch {
        return [];
      }
    },
  });
  return useMemo(() => {
    const members = people.data ?? [];
    const names = new Map(members.map((member) => [member.user_id, member.full_name || member.email]));
    const options: Option[] = members.map((member) => ({ value: member.user_id, label: member.full_name || member.email }));
    return { members, options, nameOf: (id: string | null | undefined) => (id ? (names.get(id) ?? "") : "") };
  }, [people.data]);
}

export function useBranches() {
  const { tenant } = useWorkspace();
  const branches = useQuery({
    queryKey: ["classic", "po", "branches", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: async () => {
      try {
        return await fetchBranches(tenant.id);
      } catch {
        return [];
      }
    },
  });
  return useMemo(() => {
    const list = branches.data ?? [];
    const names = new Map(list.map((branch) => [branch.id, branch.name]));
    const options: Option[] = list.filter((branch) => branch.active).map((branch) => ({ value: branch.id, label: branch.name }));
    return { list, options, nameOf: (id: string | null | undefined) => (id ? (names.get(id) ?? "") : "") };
  }, [branches.data]);
}

/** The contacts behind a page of rows, one call per distinct id, cached. */
export function useContacts(ids: (string | null | undefined)[]) {
  const { tenant } = useWorkspace();
  const unique = [...new Set(ids.filter((id): id is string => Boolean(id)))];
  const results = useQueries({
    queries: unique.map((id) => ({
      queryKey: ["classic", "po", "contact", tenant.id, id],
      staleTime: 60_000,
      retry: false,
      queryFn: async (): Promise<Contact | null> => {
        try {
          return await fetchContact(tenant.id, id);
        } catch {
          return null;
        }
      },
    })),
  });
  const byId = new Map<string, Contact>();
  unique.forEach((id, index) => {
    const found = results[index]?.data;
    if (found) byId.set(id, found);
  });
  return byId;
}

/** Starting values for the note lists, used until the client's own lists load. */
const NOTE_DEFAULTS: Record<string, Option[]> = {
  note_type: [
    { value: "GEN", label: "General" },
    { value: "CPN", label: "Contact patient" },
    { value: "SPDEL", label: "Scheduling delivery" },
    { value: "INS", label: "Insurance" },
  ],
  note_reason: [
    { value: "Attempt-1", label: "Attempt 1" },
    { value: "Attempt-2", label: "Attempt 2" },
    { value: "Attempt-3", label: "Attempt 3" },
    { value: "IIN", label: "Insurance information" },
    { value: "MISC", label: "Miscellaneous" },
  ],
  note_severity: [
    { value: "N", label: "Normal" },
    { value: "H", label: "High" },
    { value: "U", label: "Urgent" },
  ],
};

/** The client's dropdown lists (the reference module's "intake" view, which holds every
 *  list the old screens used: note type, reason, severity, document kinds and more). */
export function useLists() {
  const { tenant } = useWorkspace();
  const lists = useQuery({
    queryKey: ["classic", "po", "lists", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: async () => {
      try {
        return await fetchLists(tenant.id);
      } catch {
        return null;
      }
    },
  });
  return useMemo(() => {
    const optionsOf = (key: string): Option[] => {
      const found = lists.data?.lists.find((list) => list.key === key);
      if (found && found.options.length > 0) {
        return found.options.filter((option) => option.active).map((option) => ({ value: option.code, label: option.label }));
      }
      return NOTE_DEFAULTS[key] ?? [];
    };
    const labelOf = (key: string, code: string | null | undefined) => {
      if (!code) return "";
      const found = lists.data?.lists.find((list) => list.key === key)?.options.find((option) => option.code === code);
      return found?.label ?? NOTE_DEFAULTS[key]?.find((option) => option.value === code)?.label ?? code;
    };
    return { optionsOf, labelOf };
  }, [lists.data]);
}

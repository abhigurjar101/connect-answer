import { useQuery } from "@tanstack/react-query";

import { DAYS, type WorkingSpan } from "../../../../features/directory/api";
import { fetchReferenceLists, labelOf, optionsOf, type Lists } from "../../../../features/records/lists";
import { activeMembers } from "../../../../features/workspace/people";
import { FormGrid, SelectField, TextField, type Option } from "../../../components";

/** The shared pieces of the old Doctor / Provider and Facility pages: the directory's lists
 *  of values, the organization's people for the marketing reps, and working hours. */

/** The directory's lists (prefix, contact method, rule group, lead source, sales stage...).
 *  A page still works without them: its selects are then empty. */
export function useDirectoryLists(tenantId: string) {
  const lists = useQuery({
    queryKey: ["classic", "admin", "directory-lists", tenantId],
    queryFn: () => fetchReferenceLists(tenantId, "directory").catch(() => [] as Lists),
    staleTime: 60_000,
  });
  const found = lists.data ?? [];
  return {
    options: (key: string): Option[] => optionsOf(found, key),
    label: (key: string, code: string | null | undefined) => labelOf(found, key, code),
  };
}

/** The organization's people, to choose a marketing rep. Without permission to list them
 *  the select is empty and names show as blank. */
export function useMemberChoices(tenantId: string) {
  const people = useQuery({
    queryKey: ["classic", "admin", "active-members", tenantId],
    queryFn: () => activeMembers(tenantId).catch(() => []),
    staleTime: 60_000,
  });
  const options = (people.data ?? []).map((member) => ({ value: member.user_id, label: member.full_name || member.email }));
  const names = new Map(options.map((option) => [option.value, option.label]));
  return { options, name: (id: string | null | undefined) => (id ? (names.get(id) ?? "") : "") };
}

const DAY_OPTIONS = DAYS.map((day, index) => ({ value: String(index), label: day }));

/** The old "Office Hours" / "Working Hours" section: a row per opening time, up to three a
 *  day (a lunch break makes two). Day 0 is Monday. */
export function HoursEditor({ value, onChange, disabled }: { value: WorkingSpan[]; onChange: (next: WorkingSpan[]) => void; disabled?: boolean }) {
  const put = (index: number, patch: Partial<WorkingSpan>) => onChange(value.map((span, at) => (at === index ? { ...span, ...patch } : span)));
  return (
    <>
      {value.length === 0 ? <p className="cc-field-hint">No hours entered.</p> : null}
      {value.map((span, index) => (
        <FormGrid key={index}>
          <SelectField label="Day" options={DAY_OPTIONS} value={String(span.day)} disabled={disabled} onChange={(event) => put(index, { day: Number(event.target.value) })} />
          <TextField label="Opens" type="time" value={span.opens} disabled={disabled} onChange={(event) => put(index, { opens: event.target.value })} />
          <TextField label="Closes" type="time" value={span.closes} disabled={disabled} onChange={(event) => put(index, { closes: event.target.value })} />
          {disabled ? null : (
            <button type="button" className="ca-admin-link" aria-label={`Remove ${DAYS[span.day] ?? ""} ${span.opens}`} onClick={() => onChange(value.filter((_, at) => at !== index))}>
              Remove
            </button>
          )}
        </FormGrid>
      ))}
      {disabled ? null : (
        <div className="ca-admin-actions">
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => onChange([...value, { day: 0, opens: "08:00", closes: "17:00" }])}>
            Add Hours
          </button>
          {value.length === 0 ? (
            <button type="button" className="cc-btn cc-btn-stroked" onClick={() => onChange([0, 1, 2, 3, 4].map((day) => ({ day, opens: "08:00", closes: "17:00" })))}>
              Monday to Friday, 8 to 5
            </button>
          ) : null}
        </div>
      )}
    </>
  );
}

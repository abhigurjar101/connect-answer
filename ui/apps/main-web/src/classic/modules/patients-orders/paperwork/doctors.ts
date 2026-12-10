import { useQueries } from "@tanstack/react-query";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchPeople, fetchPersonPlaces, type Person, type Place } from "../../../../features/directory/api";

/**
 * The ordering doctors behind the paperwork screens, from the organization's directory: a
 * doctor is found by the NPI the order carries, with their phone, fax, email and the place
 * they mainly work at (the facility and place of service). A doctor the directory does not
 * have, or a directory the person may not read, leaves the cells empty.
 */

export interface Doctor {
  person: Person;
  /** The place the doctor mainly works at, else the first linked one. */
  place: Place | null;
}

/** The directory's doctors by NPI, one search per distinct NPI, cached. */
export function useDoctors(npis: (string | null | undefined)[]): Map<string, Doctor> {
  const { tenant } = useWorkspace();
  const unique = [...new Set(npis.map((npi) => (npi ?? "").trim()).filter((npi) => /^\d{10}$/.test(npi)))];
  const results = useQueries({
    queries: unique.map((npi) => ({
      queryKey: ["classic", "po", "doctor", tenant.id, npi],
      staleTime: 5 * 60_000,
      retry: false,
      queryFn: async (): Promise<Doctor | null> => {
        try {
          const page = await fetchPeople(tenant.id, { q: npi, limit: 5 });
          const person = page.rows.find((row) => row.npi === npi);
          if (!person) return null;
          let place: Place | null = null;
          try {
            const places = await fetchPersonPlaces(tenant.id, person.id);
            place = (places.find((entry) => entry.link.main) ?? places[0])?.place ?? null;
          } catch {
            place = null;
          }
          return { person, place };
        } catch {
          return null;
        }
      },
    })),
  });
  const byNpi = new Map<string, Doctor>();
  unique.forEach((npi, index) => {
    const found = results[index]?.data;
    if (found) byNpi.set(npi, found);
  });
  return byNpi;
}

export const doctorName = (person: Person | undefined) =>
  person ? [person.first_name, person.last_name].filter(Boolean).join(" ") + (person.credential ? `, ${person.credential}` : "") : "";

export const placeText = (place: Place | null | undefined) => (place ? [place.name, place.city, place.state].filter(Boolean).join(", ") : "");

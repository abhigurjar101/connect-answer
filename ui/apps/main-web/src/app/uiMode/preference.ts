import {
  getPreferencesApiV1MePreferencesGet,
  saveOrganizationDefaultsApiV1MePreferencesOrganizationPut,
  savePreferencesApiV1MePreferencesPut,
  type PreferencesResponse,
} from "@connect/api-contracts";

import { ApiError } from "../../lib/api";

/**
 * Which look of the workspace a person sees: `new` (the current screens) or `classic` (the
 * earlier product's screens, rebuilt). Kept per person on the server (`/me/preferences`,
 * key `ui`); this browser keeps a copy so the right look opens at once and offline. A
 * choice made offline is marked pending and sent at the next load.
 */
export type UiMode = "new" | "classic";

export interface UiPreference {
  /** The look that applies. */
  mode: UiMode;
  /** The person's own choice; null follows the organization. */
  chosen: UiMode | null;
  /** The organization's default for people who never chose; null is the platform's (new). */
  organizationDefault: UiMode | null;
  /** The person may set the organization's default. */
  canSetDefault: boolean;
  /** Read from this browser's copy because the server could not be reached. */
  offline: boolean;
}

interface Stored {
  mode: UiMode;
  chosen: UiMode | null;
  /** A choice not yet saved on the server. */
  pending?: boolean;
}

const KEY = "connect.ui-mode";
const key = (userId: string) => `${KEY}.${userId}`;

function asMode(value: unknown): UiMode | null {
  return value === "new" || value === "classic" ? value : null;
}

export function readLocal(userId: string): Stored | null {
  try {
    const raw = window.localStorage.getItem(key(userId));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<Stored>;
    const mode = asMode(parsed.mode);
    if (!mode) return null;
    return { mode, chosen: asMode(parsed.chosen), pending: parsed.pending === true };
  } catch {
    return null;
  }
}

export function writeLocal(userId: string, stored: Stored): void {
  try {
    window.localStorage.setItem(key(userId), JSON.stringify(stored));
  } catch {
    // Private windows and full storage: the server copy still holds the choice.
  }
}

/** This browser's copy, as a preference, before the server answers. */
export function localPreference(userId: string): UiPreference {
  const stored = readLocal(userId);
  return {
    mode: stored?.mode ?? "new",
    chosen: stored?.chosen ?? null,
    organizationDefault: null,
    canSetDefault: false,
    offline: true,
  };
}

function fromResponse(response: PreferencesResponse): UiPreference {
  const ui = response.preferences.find((item) => item.key === "ui");
  return {
    mode: asMode(ui?.effective) ?? "new",
    chosen: asMode(ui?.chosen),
    organizationDefault: asMode(ui?.organization_default),
    canSetDefault: response.can_set_defaults,
    offline: false,
  };
}

const unreachable = (error: unknown) => error instanceof ApiError && error.isNetwork;

/** The person's preference: a pending offline choice is sent first; with no server, the
 *  local copy. */
export async function loadPreference(userId: string): Promise<UiPreference> {
  const stored = readLocal(userId);
  try {
    const response = stored?.pending
      ? await savePreferencesApiV1MePreferencesPut({ ui: stored.chosen })
      : await getPreferencesApiV1MePreferencesGet();
    const found = fromResponse(response);
    writeLocal(userId, { mode: found.mode, chosen: found.chosen });
    return found;
  } catch (error) {
    if (unreachable(error)) return localPreference(userId);
    throw error;
  }
}

/** Saves the person's own choice. Offline, the choice is kept here and sent later. */
export async function saveChoice(userId: string, mode: UiMode, current: UiPreference): Promise<UiPreference> {
  writeLocal(userId, { mode, chosen: mode, pending: true });
  try {
    const found = fromResponse(await savePreferencesApiV1MePreferencesPut({ ui: mode }));
    writeLocal(userId, { mode: found.mode, chosen: found.chosen });
    return found;
  } catch (error) {
    if (unreachable(error)) return { ...current, mode, chosen: mode, offline: true };
    writeLocal(userId, { mode: current.mode, chosen: current.chosen });
    throw error;
  }
}

/** Sets (or clears, with null) the organization's default. Owners and administrators. */
export async function saveOrganizationDefault(userId: string, mode: UiMode | null): Promise<UiPreference> {
  const found = fromResponse(await saveOrganizationDefaultsApiV1MePreferencesOrganizationPut({ ui: mode }));
  writeLocal(userId, { mode: found.mode, chosen: found.chosen });
  return found;
}

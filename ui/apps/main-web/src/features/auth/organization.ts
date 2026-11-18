/**
 * The organization code people sign in to (decision D33), for example "CA-7KQ2M9XA".
 *
 * Each organization keeps its own accounts (D30), so sign-in, forgot password and invitation
 * links all name one. The last code used is remembered on this device as a convenience only:
 * storage can be blocked or cleared, and then the person types it again.
 */

const KEY = "connect.organization";
// New organizations get "CA-" codes; older ones may not, so accept what the API accepts.
const CODE = /^[A-Z0-9][A-Z0-9-]{2,39}$/;

export function normalizeCode(raw: string): string {
  return raw.trim().toUpperCase();
}

export function looksLikeCode(raw: string): boolean {
  return CODE.test(normalizeCode(raw));
}

export function rememberOrganization(code: string): void {
  try {
    window.localStorage.setItem(KEY, normalizeCode(code));
  } catch {
    // Private windows and blocked storage: nothing to remember, nothing breaks.
  }
}

export function recallOrganization(): string {
  try {
    return window.localStorage.getItem(KEY) ?? "";
  } catch {
    return "";
  }
}

/** The code an email link carries after `#`, as `org=CA-...`. */
export function organizationFromHash(hash: string): string {
  const value = new URLSearchParams(hash.replace(/^#/, "")).get("org") ?? "";
  return looksLikeCode(value) ? normalizeCode(value) : "";
}

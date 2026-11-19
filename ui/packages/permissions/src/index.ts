/**
 * Permission codes and checks for the UI (blueprint 09 §5, 11 §5).
 *
 * The catalog is generated from `x-required-permission` in `contracts/openapi.json`.
 * The UI only hides or disables; the API enforces every check.
 */
import { PERMISSION_CATALOG } from "./generated/catalog";

export { PERMISSION_CATALOG };

type CatalogCode = keyof typeof PERMISSION_CATALOG;

/**
 * A permission code. Once the API declares codes, only declared ones type-check, so a
 * renamed functionality fails the build instead of hiding a button. While the catalog
 * is empty any string is accepted.
 */
export type PermissionCode = [CatalogCode] extends [never] ? string : CatalogCode;

/** Deny 0 / Read 1 / Write 2. Deny is resolved by the server into the snapshot. */
export const AccessLevel = { deny: 0, read: 1, write: 2 } as const;
export type AccessLevel = (typeof AccessLevel)[keyof typeof AccessLevel];

/**
 * What the signed-in person may do. A plain list grants Read on each code (today's
 * staff `/admin/me`); a map carries levels (the RBAC snapshot the API will send).
 */
export type PermissionSnapshot = readonly string[] | Readonly<Record<string, AccessLevel>>;

export function levelOf(snapshot: PermissionSnapshot | null | undefined, code: string): AccessLevel {
  if (!snapshot) return AccessLevel.deny;
  if (Array.isArray(snapshot)) {
    return (snapshot as readonly string[]).includes(code) ? AccessLevel.read : AccessLevel.deny;
  }
  return (snapshot as Readonly<Record<string, AccessLevel>>)[code] ?? AccessLevel.deny;
}

export function hasPermission(
  snapshot: PermissionSnapshot | null | undefined,
  code: PermissionCode,
  level: AccessLevel = AccessLevel.read,
): boolean {
  return levelOf(snapshot, code) >= level && level > AccessLevel.deny;
}

/**
 * Staff permissions (`tenants.read`, `billing.manage`, …) come from Entra app roles, not
 * from the tenant catalog, so their codes are plain strings checked against `/admin/me`.
 */
export function hasStaffPermission(
  snapshot: PermissionSnapshot | null | undefined,
  code: string,
  level: AccessLevel = AccessLevel.read,
): boolean {
  return levelOf(snapshot, code) >= level && level > AccessLevel.deny;
}

/** True when the API declares this code. Used by tests and the contract gate. */
export function isDeclared(code: string): boolean {
  return Object.prototype.hasOwnProperty.call(PERMISSION_CATALOG, code);
}

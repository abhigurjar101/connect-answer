import type { PermissionCode } from "@connect/permissions";

import { guarded, NoAccessError as SharedNoAccessError, isNoAccess, noAccessText as sharedText } from "../../lib/access";

/**
 * Calls the Intake screens make to a shared module's routes (wave 2, step 5), and the
 * "no access" state when the person lacks that module's permission.
 *
 * The workspace has no permission snapshot of the signed-in person yet, so a call is
 * gated by the API's answer: a 403 `permission_denied` from a shared route becomes a
 * `NoAccessError` that names the permission. The general handling lives in
 * `src/lib/access.ts`; Intake keeps its own words for the permissions it needs.
 */

/** The shared permissions the Intake screens need, with the words Intake shows. */
export const SHARED_ACCESS = {
  "directory.see": "Looking up doctors and facilities",
  "directory.change": "Adding, changing and deactivating doctors and facilities",
  "coverage.see": "Looking up payers",
  "coverage.change": "Adding, changing and deactivating payers",
  "workqueue.see": "Looking at notes",
  "workqueue.change": "Writing and closing notes",
  "rules.see": "Looking at the qualification rules",
  "rules.approve": "Saving the qualification rules",
  "rules.change": "Writing draft qualification rules",
  "messaging.see": "Looking at the message wording",
  "messaging.templates.change": "Changing the message wording",
  "reference.lists.change": "Changing the values in the lists",
  "documents.originals.see": "Opening a fax's version from before a redaction, such as its original",
} as const satisfies Partial<Record<PermissionCode, string>>;

export type SharedPermission = keyof typeof SHARED_ACCESS;

/** What the person sees when a shared route refuses them. */
export function noAccessText(permission: SharedPermission, what: string): string {
  return sharedText(permission, what, SHARED_ACCESS[permission]);
}

/** A shared route refused the person: they lack `permission`. */
export class NoAccessError extends SharedNoAccessError {
  declare readonly permission: SharedPermission;

  constructor(permission: SharedPermission, what: string, correlationId?: string) {
    super(permission, what, correlationId, SHARED_ACCESS[permission]);
  }
}

export { isNoAccess };

/** Runs one call to a shared route that needs `permission`, naming `what` it reaches. */
export async function shared<T>(permission: SharedPermission, what: string, call: () => Promise<T>): Promise<T> {
  try {
    return await guarded(permission, what, call, SHARED_ACCESS[permission]);
  } catch (caught: unknown) {
    if (caught instanceof SharedNoAccessError && !(caught instanceof NoAccessError)) {
      throw new NoAccessError(permission, what, caught.correlationId);
    }
    throw caught;
  }
}

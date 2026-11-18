/**
 * The client session for main-web. `unknown` until a page that needs it asks.
 *
 * The BFF's `/bff/session` says who is signed in; the person and their organization then
 * come from the API's `/auth/me` through the BFF (decision D32: the only way in).
 */
import { createBffSessionAdapter, SessionStore, type BffSessionSnapshot } from "@connect/auth-core";
import { createSessionContext } from "@connect/auth-core/react";
import { clearOnSignOut } from "@connect/cache-policy";

import { fetchSession, type Session } from "../features/auth/api";
import { ApiError, bff } from "../lib/api";
import { queryClient } from "./queryClient";

export type { Session };
export type { SessionStatus } from "@connect/auth-core";

/** The app's session for a BFF snapshot. */
async function toSession(snapshot: BffSessionSnapshot): Promise<Session> {
  try {
    const found = await fetchSession();
    if (found) return found;
  } catch (error) {
    if (!(error instanceof ApiError) || error.isNetwork) throw error;
  }
  // The API did not describe the person: keep the ids the BFF gave, no organizations.
  return { user: { id: snapshot.user_id, email: "", full_name: "" }, tenants: [] };
}

const adapter = createBffSessionAdapter<Session>(bff, toSession);

export const sessionStore = new SessionStore<Session>(adapter, {
  onSignedOut: () => clearOnSignOut(queryClient),
});

export const { SessionProvider, useSession } = createSessionContext<Session>();

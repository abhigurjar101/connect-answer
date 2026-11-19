/**
 * Session handling shared by the portals and mobile (blueprint 13 §1, decisions 004 and 006).
 *
 * Feature code reads a session snapshot and never sees how the session is held. Two
 * adapters sit behind it:
 *
 * - `createBffSessionAdapter` (see `./bff`): the production adapter. The BFF host
 *   (Hydra + PKCE) holds the tokens; the browser has only its HttpOnly cookie.
 * - `createCookieSessionAdapter`: the API's own HttpOnly cookie session, kept as the
 *   fallback while the BFF rolls out. Page code holds no token either way.
 *
 * Swapping adapters needs no change in feature screens.
 *
 * Nothing here writes tokens, prompts or permissions to browser storage.
 */

export type SessionStatus = "unknown" | "loading" | "signed_in" | "signed_out" | "unreachable";

export interface SessionSnapshot<TSession> {
  status: SessionStatus;
  session: TSession | null;
}

export interface SessionAdapter<TSession> {
  readonly kind: "cookie" | "bff";
  /** Who is signed in, or null for nobody. Throws when the server cannot be reached. */
  load(): Promise<TSession | null>;
  /** Ends the session on the server. */
  signOut(): Promise<void>;
}

/** The current API session: an HttpOnly cookie set by `/api/v1/auth/login`. */
export function createCookieSessionAdapter<TSession>(calls: {
  fetchSession: () => Promise<TSession | null>;
  signOut: () => Promise<void>;
}): SessionAdapter<TSession> {
  return { kind: "cookie", load: calls.fetchSession, signOut: calls.signOut };
}

export {
  BFF_CSRF_HEADER,
  createBffClient,
  createBffSessionAdapter,
  type BffClient,
  type BffClientOptions,
  type BffSessionSnapshot,
  type BffOrganization,
  type HydraLoginResult,
} from "./bff";

export { createPasskey, passkeyCancelled, passkeysSupported, getPasskey } from "./passkey";

/**
 * Holds the snapshot and tells subscribers when it changes. `unknown` until a page that
 * needs the session asks, so a visitor on a public page makes no session request.
 */
export class SessionStore<TSession> {
  private snapshot: SessionSnapshot<TSession> = { status: "unknown", session: null };
  private requested = false;
  private readonly listeners = new Set<() => void>();

  constructor(
    private readonly adapter: SessionAdapter<TSession>,
    private readonly hooks: { onSignedOut?: () => void } = {},
  ) {}

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  getSnapshot = (): SessionSnapshot<TSession> => this.snapshot;

  private set(next: SessionSnapshot<TSession>) {
    this.snapshot = next;
    this.listeners.forEach((listener) => listener());
  }

  /** Ask the server who is signed in. Safe to call from several pages at once. */
  load = (): void => {
    if (this.requested) return;
    this.requested = true;
    this.set({ status: "loading", session: null });
    this.adapter
      .load()
      .then((found) => this.set({ status: found ? "signed_in" : "signed_out", session: found }))
      .catch(() => {
        this.requested = false;
        this.set({ status: "unreachable", session: null });
      });
  };

  /** Store the session a successful sign-in returned. */
  establish = (session: TSession): void => {
    this.requested = true;
    this.set({ status: "signed_in", session });
  };

  /** Ends the session. Even if the call fails, this device stops showing signed-in data. */
  signOut = async (): Promise<void> => {
    try {
      await this.adapter.signOut();
    } finally {
      this.requested = true;
      this.set({ status: "signed_out", session: null });
      this.hooks.onSignedOut?.();
    }
  };
}

import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { fetchSession, signOut as apiSignOut, type Session } from "../features/auth/api";

/**
 * The client session. `unknown` until a page that needs it asks, so a visitor
 * on the marketing pages makes no session request.
 */
export type SessionStatus = "unknown" | "loading" | "signed_in" | "signed_out" | "unreachable";

interface SessionContextValue {
  status: SessionStatus;
  session: Session | null;
  /** Ask the API who is signed in. Safe to call from several pages at once. */
  load: () => void;
  /** Store the session a successful sign-in returned. */
  establish: (session: Session) => void;
  signOut: () => Promise<void>;
}

const SessionContext = createContext<SessionContextValue | null>(null);

export function AppProviders({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<SessionStatus>("unknown");
  const [session, setSession] = useState<Session | null>(null);
  const requested = useRef(false);

  const load = useCallback(() => {
    if (requested.current) return;
    requested.current = true;
    setStatus("loading");
    fetchSession()
      .then((found) => {
        setSession(found);
        setStatus(found ? "signed_in" : "signed_out");
      })
      .catch(() => {
        requested.current = false;
        setStatus("unreachable");
      });
  }, []);

  const establish = useCallback((next: Session) => {
    requested.current = true;
    setSession(next);
    setStatus("signed_in");
  }, []);

  const signOut = useCallback(async () => {
    try {
      await apiSignOut();
    } finally {
      // Even if the call failed, stop showing the workspace on this device.
      requested.current = true;
      setSession(null);
      setStatus("signed_out");
    }
  }, []);

  const sessionValue = useMemo(
    () => ({ status, session, load, establish, signOut }),
    [status, session, load, establish, signOut],
  );
  return (
    <SessionContext.Provider value={sessionValue}>{children}</SessionContext.Provider>
  );
}

export function useSession(): SessionContextValue {
  const value = useContext(SessionContext);
  if (!value) {
    throw new Error("useSession must be used within AppProviders");
  }
  return value;
}

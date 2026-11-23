import { createContext, useContext, useSyncExternalStore, type ReactNode } from "react";

import type { SessionStatus, SessionStore } from "./index";

export interface SessionValue<TSession> {
  status: SessionStatus;
  session: TSession | null;
  load: () => void;
  establish: (session: TSession) => void;
  signOut: () => Promise<void>;
}

/**
 * React bindings for a `SessionStore`, typed by the app's session shape.
 *
 *     const { SessionProvider, useSession } = createSessionContext<Session>();
 */
export function createSessionContext<TSession>() {
  const Context = createContext<SessionStore<TSession> | null>(null);

  function SessionProvider({
    store,
    children,
  }: {
    store: SessionStore<TSession>;
    children: ReactNode;
  }) {
    return <Context.Provider value={store}>{children}</Context.Provider>;
  }

  function useSession(): SessionValue<TSession> {
    const store = useContext(Context);
    if (!store) throw new Error("useSession must be used within SessionProvider");
    const snapshot = useSyncExternalStore(store.subscribe, store.getSnapshot, store.getSnapshot);
    return {
      status: snapshot.status,
      session: snapshot.session,
      load: store.load,
      establish: store.establish,
      signOut: store.signOut,
    };
  }

  return { SessionProvider, useSession };
}

import { useEffect } from "react";
import { Navigate, Outlet, useLocation } from "react-router";

import type { LoginLocationState } from "../features/auth/LoginPage";
import { useSession } from "./session";

/**
 * Gate for the client workspace. This only decides what the browser shows: the API
 * checks the session and the tenant on every request, whatever this component does.
 */
export function RequireSession() {
  const location = useLocation();
  const { status, load } = useSession();

  useEffect(() => {
    load();
  }, [load]);

  if (status === "signed_in") return <Outlet />;
  if (status === "signed_out") {
    const state: LoginLocationState = {
      from: `${location.pathname}${location.search}${location.hash}`,
    };
    return <Navigate to="/login" replace state={state} />;
  }
  if (status === "unreachable") {
    return (
      <main className="gate" id="content">
        <h1>We couldn&apos;t reach Connect Answer</h1>
        <p>Check your connection, then try again.</p>
        <button type="button" onClick={load}>
          Try again
        </button>
      </main>
    );
  }
  return (
    <main className="gate" id="content">
      <p role="status">Loading your workspace...</p>
    </main>
  );
}

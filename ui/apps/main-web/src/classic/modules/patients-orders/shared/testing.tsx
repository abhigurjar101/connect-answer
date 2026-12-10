import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter, Route, Routes } from "react-router";

import { WorkspaceProvider } from "../../../../app/WorkspaceContext";
import { ClassicToastProvider, ConfirmProvider } from "../../../components";

/**
 * Test helpers for this module. Each test file mocks the session first:
 *
 *   vi.mock("../../../../app/session", () => ({ useSession: () => testSession }));
 *
 * (import `testSession` with `vi.hoisted` or define it inline), then the feature api it uses,
 * then renders a page with `showClassic(<Page />, { at, path })`. Synthetic data only.
 */

export const testSession = {
  session: {
    user: { id: "u1", email: "avery@example.test", full_name: "Avery Example" },
    tenants: [{ id: "t1", name: "Example Medical", role: "owner", lifecycle_status: "active" }],
  },
  signOut: () => undefined,
};

/** Renders a page at `at`, matched by `path` so `useParams` works, with the classic providers. */
export function showClassic(page: ReactNode, { at = "/", path = "*" }: { at?: string; path?: string } = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[at]}>
        <div className="ca-classic">
          <ClassicToastProvider>
            <ConfirmProvider>
              <WorkspaceProvider fallback={<p>No organization</p>}>
                <Routes>
                  <Route path={path} element={page} />
                  <Route path="*" element={<p>Somewhere else</p>} />
                </Routes>
              </WorkspaceProvider>
            </ConfirmProvider>
          </ClassicToastProvider>
        </div>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

export const stamp = {
  created_at: "2026-11-26T15:00:00Z",
  created_by: null,
  updated_at: "2026-11-26T15:00:00Z",
  updated_by: null,
};

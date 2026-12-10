import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { createMemoryRouter, RouterProvider } from "react-router";

import { WorkspaceProvider } from "../../../app/WorkspaceContext";
import { ConfirmProvider } from "../../components/Dialog";
import { ClassicToastProvider } from "../../components/Toasts";

/**
 * Test helpers for the admin pages. Each test file mocks the session first:
 *
 * ```ts
 * vi.mock("../../../../app/session", () => ({ useSession: () => ({ session: TEST_SESSION, signOut: vi.fn() }) }));
 * ```
 * (from a sub-folder; `vi.mock` is hoisted, so import TEST_SESSION with `vi.hoisted` or
 * inline the object). Then `showAdmin(<Page />, { path, at })`.
 */
export const TEST_SESSION = {
  user: { id: "u1", email: "avery@example.test", full_name: "Avery Example" },
  tenants: [{ id: "t1", name: "Example Medical", role: "owner", lifecycle_status: "active" }],
};

/** Renders one admin page with what the classic shell gives it. `path` is the route
 *  pattern (with `:params`), `at` the address opened (defaults to `path`). */
export function showAdmin(element: ReactElement, options: { path?: string; at?: string } = {}) {
  const path = options.path ?? "/classic/admin/adminDashboard";
  const router = createMemoryRouter(
    [
      {
        path,
        element: <div className="ca-classic">{element}</div>,
      },
      { path: "*", element: <p>Elsewhere</p> },
    ],
    { initialEntries: [options.at ?? path] },
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <QueryClientProvider client={client}>
      <ClassicToastProvider>
        <ConfirmProvider>
          <WorkspaceProvider fallback={<p>No organization</p>}>
            <RouterProvider router={router} />
          </WorkspaceProvider>
        </ConfirmProvider>
      </ClassicToastProvider>
    </QueryClientProvider>,
  );
  return { ...view, router };
}

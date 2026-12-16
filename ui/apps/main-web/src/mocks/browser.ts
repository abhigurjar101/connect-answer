/**
 * Mock mode: main-web runs on the MSW handlers Orval generates from `contracts/openapi.json`,
 * with no API, BFF or database. Only loaded when built with `VITE_API_MOCKS=1`:
 *
 *   $env:VITE_API_MOCKS="1"; pnpm --filter @connect/main-web build; pnpm --filter @connect/main-web preview
 *
 * Data is made up from one seed: the same visit gives the same data, but values depend on the
 * order of requests. A screen that needs stable, realistic data gets a typed fixture here.
 */
import type { AccessResponse, PersonAccessResponse, PreferencesResponse, SessionResponse, TenantModuleResponse } from "@connect/api-contracts";
import {
  getConnectAnswerAIMock,
  getGetPreferencesApiV1MePreferencesGetMockHandler,
  getMeApiV1AuthMeGetMockHandler,
  getMemberPermissionsApiV1TenantsTenantIdMembersUserIdPermissionsGetMockHandler,
  getModulesApiV1TenantsTenantIdModulesGetMockHandler,
  getMyAccessApiV1AuthMeAccessGetMockHandler,
  getSavePreferencesApiV1MePreferencesPutMockHandler,
} from "@connect/api-contracts/mocks";
import { PERMISSION_CATALOG } from "@connect/permissions";
import type { BffSessionSnapshot } from "@connect/auth-core";
import { faker } from "@faker-js/faker";
import { http, HttpResponse } from "msw";
import { setupWorker } from "msw/browser";

import { importingMockHandlers } from "./importingMocks";

faker.seed(20261214);

/** The signed-in demo person: an owner of one active organization. */
export const DEMO_SESSION: SessionResponse = {
  user: { id: "00000000-0000-4000-8000-000000000001", email: "demo.owner@example.test", full_name: "Demo Owner" },
  tenants: [
    {
      id: "00000000-0000-4000-8000-0000000000a1",
      name: "Demo DME",
      slug: "demo-dme",
      role: "owner",
      code: "DEMO",
      lifecycle_status: "active",
    },
  ],
};

/** The owner may do everything: every permission in the catalog at "write". */
const OWNER_SHEET: PersonAccessResponse = {
  user_id: DEMO_SESSION.user.id,
  email: DEMO_SESSION.user.email,
  full_name: DEMO_SESSION.user.full_name,
  role: "owner",
  role_label: "Owner",
  locked: "",
  features: [
    {
      code: "all",
      name: "Everything",
      functionalities: Object.keys(PERMISSION_CATALOG).map((code) => ({
        code,
        name: code,
        from_role: "write",
        on_person: null,
        effective: "write",
      })),
    },
  ],
};

/** The owner's access snapshot (`GET /auth/me/access`, G3): every catalog code at "write". */
const OWNER_ACCESS: AccessResponse = {
  tenant_id: "00000000-0000-4000-8000-0000000000a1",
  role: "owner",
  permissions: Object.fromEntries(Object.keys(PERMISSION_CATALOG).map((code) => [code, "write"])),
  refresh_seconds: 300,
};

/** Every product module turned on (the backend's catalog, tenants/domain/modules.py). */
const ALL_MODULES: TenantModuleResponse[] = ["brain", "employees", "contacts", "calls", "outreach", "intake", "workqueue", "workflows", "plans", "billing"].map(
  (key) => ({ key, name: key, description: "", enabled: true }),
);

/** The look the demo owner last chose, so the "New look" switch sticks for this page load. */
let chosenLook: string | null = null;
const preferences = (): PreferencesResponse => ({
  preferences: [{ key: "ui", chosen: chosenLook, organization_default: null, effective: chosenLook ?? "new" }],
  can_set_defaults: true,
});

const snapshot: BffSessionSnapshot = {
  authenticated: true,
  user_id: DEMO_SESSION.user.id,
  tenant_key: "DEMO",
  expires_at: "2099-01-01T00:00:00Z",
};

// The first matching handler answers, so the fixed ones come before the generated list.
const worker = setupWorker(
  // The BFF's own routes: not in the API contract. The session is typed by auth-core; one
  // organization means no other to switch to.
  http.get("*/bff/session", () => HttpResponse.json(snapshot)),
  http.get("*/bff/organizations", () => HttpResponse.json({ items: [] })),
  http.get("*/bff/agency", () => HttpResponse.json({ items: [] })),
  getMeApiV1AuthMeGetMockHandler(DEMO_SESSION),
  getMyAccessApiV1AuthMeAccessGetMockHandler(OWNER_ACCESS),
  getMemberPermissionsApiV1TenantsTenantIdMembersUserIdPermissionsGetMockHandler(OWNER_SHEET),
  getModulesApiV1TenantsTenantIdModulesGetMockHandler(ALL_MODULES),
  getGetPreferencesApiV1MePreferencesGetMockHandler(preferences),
  getSavePreferencesApiV1MePreferencesPutMockHandler(async ({ request }) => {
    chosenLook = (await request.json()).ui ?? chosenLook;
    return preferences();
  }),
  ...importingMockHandlers,
  ...getConnectAnswerAIMock(),
);

export async function startMocks(): Promise<void> {
  await worker.start({
    quiet: true,
    // Say when a call has no handler, so nothing silently reaches a real server.
    onUnhandledRequest: (request, print) => {
      if (/\/(bff|api)\//.test(new URL(request.url).pathname)) print.warning();
    },
  });
  const badge = document.createElement("div");
  badge.textContent = "Mock data";
  badge.setAttribute("role", "status");
  badge.className = "mock-badge";
  document.body.append(badge);
}

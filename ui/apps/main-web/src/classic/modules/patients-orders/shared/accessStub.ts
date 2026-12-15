import { vi } from "vitest";

/**
 * Stands in for the BFF at the HTTP layer: `GET /bff/api/auth/me/access` answers with these
 * permissions (code -> "read" | "write"; an absent code is denied); any other call is a 404.
 * Returns the fetch mock, so a test can see what was asked. Synthetic data only.
 */
export function stubAccess(permissions: Record<string, "read" | "write">) {
  const calls = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input instanceof Request ? input.url : input);
    if (url.includes("/auth/me/access")) {
      return new Response(
        JSON.stringify({ tenant_id: "t1", role: "member", permissions, refresh_seconds: 30 }),
        { status: 200, headers: { "content-type": "application/json" } },
      );
    }
    return new Response(JSON.stringify({ detail: "not found" }), {
      status: 404,
      headers: { "content-type": "application/json" },
    });
  });
  vi.stubGlobal("fetch", calls);
  return calls;
}

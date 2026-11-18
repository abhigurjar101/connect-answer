import { createApiClient } from "@connect/api-client";
import { describe, expect, it, vi } from "vitest";

import { readConfig } from "./config";
import { createSessionStore, signIn, type Session } from "./session";
import { summarize } from "./summary";

const session: Session = {
  user: { id: "u1", email: "owner@example.test", full_name: "Ada Lovelace" },
  tenants: [
    { id: "t1", name: "Acme DME", role: "owner", lifecycle_status: "active" },
    { id: "t2", name: "Old Co", role: "member", lifecycle_status: "suspended" },
  ],
};

function api(fetchMock: unknown) {
  return createApiClient({ baseUrl: "http://api.test", platform: "ios", clientVersion: "0.1.0", fetch: fetchMock as typeof fetch });
}

describe("mobile sign-in", () => {
  it("uses the shared Zod schema before calling the API", async () => {
    const fetchMock = vi.fn();
    const result = await signIn(api(fetchMock), { email: "nope", password: "" });
    expect(result).toEqual({
      ok: false,
      fieldErrors: {
        email: "Enter an email address like name@company.com.",
        password: "Enter your password.",
      },
    });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("signs in through the shared api-client with the mobile platform header", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify(session), { status: 200 }));
    const result = await signIn(api(fetchMock), { email: " owner@example.test ", password: "pw" });
    expect(result).toEqual({ ok: true, session });
    const init = fetchMock.mock.calls[0]?.[1] as RequestInit;
    expect(init.headers).toMatchObject({ "x-client-platform": "ios" });
    expect(init.body).toBe('{"email":"owner@example.test","password":"pw"}');
  });

  it("treats a 401 from /auth/me as signed out", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 401 }));
    const store = createSessionStore(api(fetchMock));
    store.load();
    await vi.waitFor(() => expect(store.getSnapshot().status).toBe("signed_out"));
  });
});

describe("home summary", () => {
  it("greets by first name and counts open organizations", () => {
    expect(summarize(session)).toEqual({ greeting: "Hello, Ada", line: "1 of 2 organizations open." });
    expect(summarize(null).greeting).toBe("Welcome");
  });
});

describe("readConfig", () => {
  it("falls back to the local API", () => {
    expect(readConfig(undefined, undefined)).toEqual({ apiBaseUrl: "http://localhost:8000", version: "0.1.0" });
  });
});

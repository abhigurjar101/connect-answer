import { act, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import {
  BFF_CSRF_HEADER,
  createBffClient,
  createBffSessionAdapter,
  createCookieSessionAdapter,
  SessionStore,
} from "./index";
import { createSessionContext } from "./react";

interface Who {
  email: string;
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe("SessionStore", () => {
  it("loads once and reports who is signed in", async () => {
    const fetchSession = vi.fn().mockResolvedValue({ email: "a@b.test" });
    const store = new SessionStore<Who>(
      createCookieSessionAdapter({ fetchSession, signOut: vi.fn() }),
    );
    expect(store.getSnapshot().status).toBe("unknown");
    store.load();
    store.load();
    expect(store.getSnapshot().status).toBe("loading");
    await vi.waitFor(() => expect(store.getSnapshot().status).toBe("signed_in"));
    expect(fetchSession).toHaveBeenCalledTimes(1);
    expect(store.getSnapshot().session).toEqual({ email: "a@b.test" });
  });

  it("is unreachable when the server cannot be reached, and can try again", async () => {
    const first = deferred<Who | null>();
    const fetchSession = vi.fn().mockReturnValueOnce(first.promise).mockResolvedValue(null);
    const store = new SessionStore<Who>(
      createCookieSessionAdapter({ fetchSession, signOut: vi.fn() }),
    );
    store.load();
    first.reject(new Error("offline"));
    await vi.waitFor(() => expect(store.getSnapshot().status).toBe("unreachable"));
    store.load();
    await vi.waitFor(() => expect(store.getSnapshot().status).toBe("signed_out"));
  });

  it("signs out locally even when the server call fails, and clears caches", async () => {
    const onSignedOut = vi.fn();
    const store = new SessionStore<Who>(
      createCookieSessionAdapter({
        fetchSession: vi.fn(),
        signOut: vi.fn().mockRejectedValue(new Error("offline")),
      }),
      { onSignedOut },
    );
    store.establish({ email: "a@b.test" });
    await expect(store.signOut()).rejects.toThrow("offline");
    expect(store.getSnapshot()).toEqual({ status: "signed_out", session: null });
    expect(onSignedOut).toHaveBeenCalledTimes(1);
  });
});

const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });

describe("BFF session adapter", () => {
  const snapshot = {
    authenticated: true,
    user_id: "u1",
    tenant_key: "acme",
    expires_at: "2026-11-18T12:00:00Z",
  };

  it("reads /bff/session, maps it to the app session, and treats 401 as signed out", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(json(200, snapshot))
      .mockResolvedValueOnce(new Response(null, { status: 401 }))
      .mockResolvedValueOnce(json(200, { ...snapshot, authenticated: false }));
    const client = createBffClient({ baseUrl: "http://localhost:8010/", fetch: fetchMock });
    const adapter = createBffSessionAdapter<Who>(client, async (found) => ({ email: found.user_id }));
    await expect(adapter.load()).resolves.toEqual({ email: "u1" });
    await expect(adapter.load()).resolves.toBeNull();
    await expect(adapter.load()).resolves.toBeNull();
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://localhost:8010/bff/session");
    expect(init.credentials).toBe("include");
  });

  it("logs out with the CSRF header and follows logout_url", async () => {
    const navigate = vi.fn();
    const fetchMock = vi.fn().mockResolvedValue(json(200, { logout_url: "http://hydra.test/logout" }));
    const client = createBffClient({ baseUrl: "", fetch: fetchMock, navigate });
    await createBffSessionAdapter<Who>(client, async () => ({ email: "" })).signOut();
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/bff/logout");
    expect(init.method).toBe("POST");
    expect(init.headers).toMatchObject(BFF_CSRF_HEADER);
    expect(navigate).toHaveBeenCalledWith("http://hydra.test/logout");
  });

  it("starts sign-in with return_to and rewrites API paths", () => {
    const navigate = vi.fn();
    const client = createBffClient({ baseUrl: "http://localhost:8010", navigate });
    client.startLogin("/app/users?tab=1");
    expect(navigate).toHaveBeenCalledWith(
      "http://localhost:8010/bff/login?return_to=%2Fapp%2Fusers%3Ftab%3D1",
    );
    expect(client.rewriteApiPath("/api/v1/auth/me")).toBe("/bff/api/auth/me");
    expect(client.rewriteApiPath("/api/v10/x")).toBe("/api/v10/x");
  });
});

describe("Hydra login", () => {
  const input = {
    loginChallenge: "c".repeat(2048),
    organization: " CA-7KQ2M9XA ",
    email: "a@b.co",
    password: "pw",
  };

  it("posts the challenge as JSON and returns the redirect", async () => {
    const fetchMock = vi.fn().mockResolvedValue(json(200, { redirect_to: "http://hydra.test/next" }));
    const client = createBffClient({ baseUrl: "http://localhost:8010", fetch: fetchMock });
    await expect(client.submitLogin(input)).resolves.toEqual({
      kind: "redirect",
      redirectTo: "http://hydra.test/next",
    });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://localhost:8010/bff/hydra/login");
    expect(init.credentials).toBe("include");
    expect(JSON.parse(init.body as string)).toEqual({
      login_challenge: input.loginChallenge,
      organization: "CA-7KQ2M9XA",
      email: "a@b.co",
      password: "pw",
    });
  });

  it("looks an organization up by its code, and answers null for an unknown one", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(json(200, { code: "CA-7KQ2M9XA", name: "Acme DME" }))
      .mockResolvedValueOnce(json(404, { error: { code: "tenant_not_found", message: "x" } }));
    const client = createBffClient({ baseUrl: "http://localhost:8010", fetch: fetchMock });
    await expect(client.organization(" CA-7KQ2M9XA ")).resolves.toEqual({
      code: "CA-7KQ2M9XA",
      name: "Acme DME",
    });
    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      "http://localhost:8010/bff/organization?code=CA-7KQ2M9XA",
    );
    await expect(client.organization("CA-NOPE0000")).resolves.toBeNull();
  });

  it("asks for the code step when the person has an authenticator, then sends the code", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(json(200, { mfa_required: true, mfa_ticket: "ticket-1" }))
      .mockResolvedValueOnce(json(200, { redirect_to: "http://hydra.test/next" }));
    const client = createBffClient({ baseUrl: "http://localhost:8010", fetch: fetchMock });
    await expect(client.submitLogin(input)).resolves.toEqual({ kind: "mfa", ticket: "ticket-1" });
    await expect(
      client.submitMfa({ loginChallenge: "c1", ticket: "ticket-1", code: " 123456 " }),
    ).resolves.toEqual({ kind: "redirect", redirectTo: "http://hydra.test/next" });
    const [url, init] = fetchMock.mock.calls[1] as [string, RequestInit];
    expect(url).toBe("http://localhost:8010/bff/hydra/login/mfa");
    expect((init.headers as Record<string, string>)["x-connect-bff"]).toBe("1");
    expect(JSON.parse(init.body as string)).toEqual({
      login_challenge: "c1",
      mfa_ticket: "ticket-1",
      code: "123456",
    });
  });

  it.each([401, 403, 429])("reports %s with the BFF's message", async (status) => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(json(status, { error: { code: `e${status}`, message: `m${status}` } }));
    const client = createBffClient({ fetch: fetchMock });
    await expect(client.submitLogin(input)).resolves.toEqual({
      kind: "error",
      status,
      code: `e${status}`,
      message: `m${status}`,
    });
  });
});

describe("createSessionContext", () => {
  it("re-renders when the session changes", () => {
    const { SessionProvider, useSession } = createSessionContext<Who>();
    const store = new SessionStore<Who>(
      createCookieSessionAdapter({ fetchSession: vi.fn(), signOut: vi.fn() }),
    );
    function Probe() {
      const { status, session } = useSession();
      return <p>{session ? session.email : status}</p>;
    }
    render(
      <SessionProvider store={store}>
        <Probe />
      </SessionProvider>,
    );
    expect(screen.getByText("unknown")).toBeTruthy();
    act(() => store.establish({ email: "owner@example.test" }));
    expect(screen.getByText("owner@example.test")).toBeTruthy();
  });
});

import { describe, expect, it, vi } from "vitest";

import {
  ApiError,
  configureApiClient,
  contractFetch,
  createApiClient,
  errorFromBody,
  messageOf,
  resolveApiBase,
  unwrap,
} from "./index";

function respond(status: number, body: unknown, headers: Record<string, string> = {}) {
  return vi.fn().mockResolvedValue(
    new Response(body === undefined ? null : JSON.stringify(body), {
      status,
      headers: { "content-type": "application/json", ...headers },
    }),
  );
}

describe("unwrap", () => {
  it("returns the envelope's data", () => {
    const body = {
      success: true,
      status: 200,
      code: "ok",
      message: "",
      data: { id: 1 },
      errors: [],
      correlation_id: "c1",
    };
    expect(unwrap(200, body)).toEqual({ id: 1 });
  });

  it("returns a plain body as it is", () => {
    expect(unwrap(200, { id: 2 })).toEqual({ id: 2 });
  });

  it("throws when an envelope reports failure", () => {
    const body = {
      success: false,
      status: 409,
      code: "conflict",
      message: "already exists",
      data: null,
      errors: [],
      correlation_id: "c2",
    };
    expect(() => unwrap(200, body)).toThrow(ApiError);
  });
});

describe("errorFromBody", () => {
  it("reads the envelope's field errors and correlation id", () => {
    const error = errorFromBody(400, {
      success: false,
      status: 400,
      code: "validation_failed",
      message: "check the form",
      data: null,
      errors: [{ field: "email", code: "invalid", message: "enter an email" }],
      correlation_id: "abc",
    });
    expect(error.code).toBe("validation_failed");
    expect(error.fieldMessage("email")).toBe("enter an email");
    expect(error.correlationId).toBe("abc");
  });

  it("reads today's error object", () => {
    const error = errorFromBody(403, { error: { code: "forbidden", message: "not allowed" } });
    expect(error.status).toBe(403);
    expect(error.code).toBe("forbidden");
    expect(error.message).toBe("not allowed");
  });

  it("reads FastAPI's detail list as field errors", () => {
    const error = errorFromBody(422, {
      detail: [{ loc: ["body", "email"], msg: "field required", type: "missing" }],
    });
    expect(error.fieldErrors).toEqual([
      { field: "email", code: "missing", message: "field required" },
    ]);
  });

  it("falls back to a generic message", () => {
    expect(errorFromBody(500, "oops").message).toMatch(/didn't work/);
  });
});

describe("createApiClient", () => {
  it("sends the cookie, the client headers and JSON, and unwraps the envelope", async () => {
    const fetchMock = respond(200, {
      success: true,
      status: 200,
      code: "ok",
      message: "",
      data: { ok: true },
      errors: [],
      correlation_id: "x",
    });
    const client = createApiClient({
      baseUrl: "http://api.test/",
      clientVersion: "1.2.3",
      platform: "web",
      fetch: fetchMock,
    });
    await expect(client.request("/things", { method: "POST", body: { a: 1 } })).resolves.toEqual({
      ok: true,
    });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://api.test/api/v1/things");
    expect(init.credentials).toBe("include");
    expect(init.body).toBe('{"a":1}');
    expect(init.headers).toMatchObject({
      "content-type": "application/json",
      "x-client-version": "1.2.3",
      "x-client-platform": "web",
    });
  });

  it("throws ApiError with the request id on failure", async () => {
    const client = createApiClient({
      baseUrl: "http://api.test",
      fetch: respond(404, { error: { code: "not_found", message: "no such thing" } }, {
        "x-request-id": "req-9",
      }),
    });
    const error = await client.request("/missing").catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).correlationId).toBe("req-9");
    expect(messageOf(error)).toBe("No such thing.");
  });

  it("reports a network failure as status 0", async () => {
    const client = createApiClient({
      baseUrl: "http://api.test",
      fetch: vi.fn().mockRejectedValue(new TypeError("Failed to fetch")),
    });
    const error = (await client.request("/x").catch((caught: unknown) => caught)) as ApiError;
    expect(error.isNetwork).toBe(true);
  });

  it("routes through the BFF: rewrites the path and adds the CSRF header to writes only", async () => {
    const fetchMock = vi.fn().mockImplementation(async () => new Response("{}", { status: 200 }));
    const client = createApiClient({
      baseUrl: "http://localhost:8010",
      rewritePath: (path) => path.replace(/^\/api\/v1/, "/bff/api"),
      mutationHeaders: { "x-connect-bff": "1" },
      fetch: fetchMock,
    });
    await client.request("/auth/me");
    await client.request("/tenants/t1/branches", { method: "POST", body: {} });
    const [getUrl, getInit] = fetchMock.mock.calls[0] as [string, RequestInit];
    const [postUrl, postInit] = fetchMock.mock.calls[1] as [string, RequestInit];
    expect(getUrl).toBe("http://localhost:8010/bff/api/auth/me");
    expect(getInit.headers).not.toHaveProperty("x-connect-bff");
    expect(postUrl).toBe("http://localhost:8010/bff/api/tenants/t1/branches");
    expect(postInit.headers).toMatchObject({ "x-connect-bff": "1" });
    expect(client.url("/x.csv")).toBe("http://localhost:8010/bff/api/x.csv");
  });

  it("resolves 204 to undefined", async () => {
    const client = createApiClient({ baseUrl: "http://api.test", fetch: respond(204, undefined) });
    await expect(client.request("/x", { method: "DELETE" })).resolves.toBeUndefined();
  });
});

describe("download", () => {
  it("returns the file and its server name, through the BFF with CSRF on a POST", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response("%PDF-1.7", {
        status: 200,
        headers: { "content-type": "application/pdf", "content-disposition": 'attachment; filename="letter-7.pdf"' },
      }),
    );
    const client = createApiClient({
      baseUrl: "http://localhost:8010",
      rewritePath: (path) => path.replace(/^\/api\/v1/, "/bff/api"),
      mutationHeaders: { "x-connect-bff": "1" },
      fetch: fetchMock,
    });
    const file = await client.download("/letters/7", { method: "POST", body: { a: 1 }, accept: "application/pdf" });
    expect(file.name).toBe("letter-7.pdf");
    expect(await file.blob.text()).toBe("%PDF-1.7");
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://localhost:8010/bff/api/letters/7");
    expect(init.credentials).toBe("include");
    expect(init.headers).toMatchObject({ accept: "application/pdf", "x-connect-bff": "1", "content-type": "application/json" });
  });

  it("leaves the name undefined and sends no CSRF header on a GET", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response("a,b", { status: 200 }));
    const client = createApiClient({ baseUrl: "http://api.test", mutationHeaders: { "x-connect-bff": "1" }, fetch: fetchMock });
    const file = await client.download("/report", { accept: "text/csv" });
    expect(file.name).toBeUndefined();
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(init.headers).not.toHaveProperty("x-connect-bff");
  });

  it("waits past the client's JSON timeout, and a call's own timeout wins", async () => {
    const slow = vi.fn().mockImplementation(
      (_url: string, init: RequestInit) =>
        new Promise((resolve, reject) => {
          const timer = setTimeout(() => resolve(new Response("a,b", { status: 200 })), 30);
          init.signal?.addEventListener("abort", () => (clearTimeout(timer), reject(new DOMException("aborted", "AbortError"))));
        }),
    );
    const client = createApiClient({ baseUrl: "http://api.test", timeoutMs: 5, fetch: slow });
    await expect(client.download("/export", { accept: "text/csv" })).resolves.toMatchObject({ name: undefined });
    const error = (await client.download("/export", { accept: "text/csv", timeoutMs: 5 }).catch((caught: unknown) => caught)) as ApiError;
    expect(error.code).toBe("timeout");
  });

  it("throws ApiError with the server's message and request id", async () => {
    const client = createApiClient({
      baseUrl: "http://api.test",
      fetch: respond(403, { error: { code: "permission_denied", message: "not allowed" } }, { "x-request-id": "req-3" }),
    });
    const error = (await client.download("/x", { accept: "application/pdf" }).catch((caught: unknown) => caught)) as ApiError;
    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(403);
    expect(error.code).toBe("permission_denied");
    expect(error.correlationId).toBe("req-3");
  });
});

describe("contractFetch", () => {
  it("routes generated operations through the configured client", async () => {
    const fetchMock = respond(200, { id: "t1" });
    configureApiClient(createApiClient({ baseUrl: "http://api.test", fetch: fetchMock }));
    await expect(contractFetch("/api/v1/tenants/t1", { method: "GET" })).resolves.toEqual({
      id: "t1",
    });
    expect(fetchMock.mock.calls[0]?.[0]).toBe("http://api.test/api/v1/tenants/t1");
  });

  it("sends a binary body as it is, with the operation's content type", async () => {
    const fetchMock = respond(200, { pieces: 1, bytes: 3 });
    configureApiClient(createApiClient({ baseUrl: "http://api.test", fetch: fetchMock }));
    const piece = new Blob([new Uint8Array([1, 2, 3])], { type: "audio/webm" });
    await contractFetch("/api/v1/x/audio/0", { method: "PUT", body: piece, headers: { "Content-Type": "audio/webm;codecs=opus" } });
    const init = fetchMock.mock.calls[0]?.[1] as RequestInit;
    expect(init.body).toBe(piece);
    expect(init.headers).toMatchObject({ "content-type": "audio/webm;codecs=opus" });
  });
});

describe("resolveApiBase", () => {
  it("uses the local API when nothing is set", () => {
    expect(resolveApiBase(undefined)).toBe("http://localhost:8000");
    expect(resolveApiBase("https://api.example.com/")).toBe("https://api.example.com");
  });
});

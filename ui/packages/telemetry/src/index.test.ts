import { afterEach, describe, expect, it } from "vitest";

import { recentEvents, redact, reportError, reportVital, resetTelemetry, setContext } from "./index";

afterEach(() => resetTelemetry());

describe("redact", () => {
  it("replaces sensitive keys at any depth", () => {
    expect(
      redact({
        route: "/app",
        password: "hunter2",
        nested: { accessToken: "abc", list: [{ cookie: "c", ok: 1 }] },
        Authorization: "Bearer x",
        otp: "123456",
        client_secret: "s",
      }),
    ).toEqual({
      route: "/app",
      password: "[redacted]",
      nested: { accessToken: "[redacted]", list: [{ cookie: "[redacted]", ok: 1 }] },
      Authorization: "[redacted]",
      otp: "[redacted]",
      client_secret: "[redacted]",
    });
  });
});

describe("reportError and reportVital", () => {
  it("records redacted events with the shared context", () => {
    setContext({ app: "main-web", sessionToken: "nope" });
    reportError(new Error("boom"), { route: "/app/users", password: "x" });
    reportVital("LCP", 1200);
    const [error, vital] = recentEvents();
    expect(error).toMatchObject({
      kind: "error",
      message: "boom",
      context: { app: "main-web", sessionToken: "[redacted]", route: "/app/users", password: "[redacted]" },
    });
    expect(vital).toMatchObject({ kind: "vital", name: "LCP", value: 1200 });
  });

  it("keeps a bounded list", () => {
    for (let index = 0; index < 60; index += 1) reportVital("CLS", index);
    expect(recentEvents()).toHaveLength(50);
  });
});

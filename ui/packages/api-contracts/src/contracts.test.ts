import { configureApiClient, createApiClient } from "@connect/api-client";
import { describe, expect, it, vi } from "vitest";

import {
  forgotPasswordApiV1AuthForgotPasswordPost,
  getMeApiV1AuthMeGetUrl,
  meApiV1AuthMeGet,
} from "./index";

describe("generated operations", () => {
  it("build the API paths from OpenAPI", () => {
    expect(getMeApiV1AuthMeGetUrl()).toBe("/api/v1/auth/me");
  });

  it("go through the shared api-client, envelope included", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            success: true,
            status: 200,
            code: "ok",
            message: "",
            data: { user: { id: "u1", email: "a@b.co", full_name: "A" }, tenants: [] },
            errors: [],
            correlation_id: "c",
          }),
          { status: 200 },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ ok: true }), { status: 202 }),
      );
    configureApiClient(createApiClient({ baseUrl: "http://api.test", fetch: fetchMock }));

    await expect(meApiV1AuthMeGet()).resolves.toMatchObject({ user: { email: "a@b.co" } });
    await expect(
      forgotPasswordApiV1AuthForgotPasswordPost({ organization: "CA-7KQ2M9XA", email: "a@b.co" }),
    ).resolves.toMatchObject({ ok: true });

    const [url, init] = fetchMock.mock.calls[1] as [string, RequestInit];
    expect(url).toBe("http://api.test/api/v1/auth/forgot-password");
    expect(init.method).toBe("POST");
    expect(init.body).toBe('{"organization":"CA-7KQ2M9XA","email":"a@b.co"}');
  });
});

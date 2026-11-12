import { describe, expect, it } from "vitest";

import { DEV_STAFF, devHeaders, entraAuthorizeUrl } from "./index";

describe("authentication", () => {
  it("builds local development headers", () => {
    const headers = devHeaders(DEV_STAFF);
    expect(headers).toMatchObject({ "X-Connect-Dev-Kind": "staff" });
  });

  it("builds an Entra authorize URL for staff", () => {
    const url = entraAuthorizeUrl({
      tenantId: "contoso",
      clientId: "client",
      redirectUri: "http://localhost:5173/admin",
    });
    expect(url).toContain("login.microsoftonline.com/contoso");
    expect(url).toContain("client_id=client");
  });
});

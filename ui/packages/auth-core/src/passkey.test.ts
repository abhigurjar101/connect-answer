import { afterEach, describe, expect, it, vi } from "vitest";

import { createBffClient } from "./bff";
import { creationOptions, fromBase64Url, getPasskey, requestOptions, toBase64Url } from "./passkey";

function bytes(...values: number[]): ArrayBuffer {
  return new Uint8Array(values).buffer;
}

afterEach(() => vi.unstubAllGlobals());

describe("passkey helpers", () => {
  it("round-trips base64url without padding", () => {
    for (const value of [bytes(), bytes(0xff), bytes(0xfb, 0xff), bytes(1, 2, 3, 250, 251, 252)]) {
      const text = toBase64Url(value);
      expect(text).not.toMatch(/[+/=]/);
      expect(new Uint8Array(fromBase64Url(text))).toEqual(new Uint8Array(value));
    }
  });

  it("turns the server's JSON options into what the browser takes", () => {
    const made = creationOptions({
      challenge: "AQID",
      rp: { id: "app.example.test", name: "Connect Answer" },
      user: { id: "BAUG", name: "pat@example.com", displayName: "Pat" },
      pubKeyCredParams: [{ type: "public-key", alg: -7 }],
      excludeCredentials: [{ type: "public-key", id: "Bwg", transports: ["internal"] }],
    });
    expect(new Uint8Array(made.challenge as ArrayBuffer)).toEqual(new Uint8Array([1, 2, 3]));
    expect(new Uint8Array(made.user.id as ArrayBuffer)).toEqual(new Uint8Array([4, 5, 6]));
    expect(made.user.name).toBe("pat@example.com");
    expect(new Uint8Array(made.excludeCredentials?.[0]?.id as ArrayBuffer)).toEqual(new Uint8Array([7, 8]));
    const asked = requestOptions({ challenge: "AQID", rpId: "app.example.test", userVerification: "required" });
    expect(asked.rpId).toBe("app.example.test");
    expect(asked.allowCredentials).toBeUndefined();
  });

  it("sends the device's answer back as JSON", async () => {
    const answer = {
      id: "Bwg",
      rawId: bytes(7, 8),
      type: "public-key",
      authenticatorAttachment: "platform",
      response: {
        clientDataJSON: bytes(1),
        authenticatorData: bytes(2),
        signature: bytes(3),
        userHandle: bytes(4),
      },
      getClientExtensionResults: () => ({}),
    };
    const get = vi.fn().mockResolvedValue(answer);
    vi.stubGlobal("navigator", { credentials: { get } });
    const json = await getPasskey({ challenge: "AQID", rpId: "app.example.test" });
    expect(json).toEqual({
      id: "Bwg",
      rawId: "Bwg",
      type: "public-key",
      authenticatorAttachment: "platform",
      response: { clientDataJSON: "AQ", authenticatorData: "Ag", signature: "Aw", userHandle: "BA" },
      clientExtensionResults: {},
    });
  });

  it("asks the BFF for options and signs in with the answer", async () => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ options: { challenge: "x" }, passkey_ticket: "t1" }), { status: 200 }),
      )
      .mockResolvedValueOnce(new Response(JSON.stringify({ redirect_to: "https://hydra.test/next" }), { status: 200 }))
      .mockResolvedValueOnce(new Response("{}", { status: 404 }));
    const client = createBffClient({ baseUrl: "http://localhost:8010", fetch });
    await expect(client.passkeyOptions({ loginChallenge: "c1", organization: " CA-1 " })).resolves.toEqual({
      options: { challenge: "x" },
      ticket: "t1",
    });
    const [url, init] = fetch.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://localhost:8010/bff/hydra/login/passkey/options");
    expect(JSON.parse(init.body as string)).toEqual({ login_challenge: "c1", organization: "CA-1" });
    expect((init.headers as Record<string, string>)["x-connect-bff"]).toBe("1");
    await expect(client.submitPasskey({ loginChallenge: "c1", ticket: "t1", credential: { id: "a" } })).resolves.toEqual(
      { kind: "redirect", redirectTo: "https://hydra.test/next" },
    );
    expect(JSON.parse((fetch.mock.calls[1] as [string, RequestInit])[1].body as string)).toEqual({
      login_challenge: "c1",
      passkey_ticket: "t1",
      credential: { id: "a" },
    });
    await expect(client.passkeyOptions({ loginChallenge: "c1", organization: "CA-NOPE" })).resolves.toBeNull();
  });

  it("reads the choice of organizations after a password that is right in several", async () => {
    const organizations = [
      { code: "CA-NORTH001", name: "North Clinic" },
      { code: "CA-SOUTH001", name: "South Supply" },
    ];
    const fetch = vi
      .fn()
      .mockResolvedValue(new Response(JSON.stringify({ choose_organization: true, organizations }), { status: 200 }));
    const client = createBffClient({ baseUrl: "", fetch });
    await expect(client.submitLogin({ loginChallenge: "c1", email: "a@b.co", password: "pw" })).resolves.toEqual({
      kind: "choose",
      organizations,
    });
    const [, init] = fetch.mock.calls[0] as [string, RequestInit];
    expect(JSON.parse(init.body as string)).toMatchObject({ organization: "", email: "a@b.co" });
  });
});

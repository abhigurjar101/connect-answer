import { ApiError } from "@connect/api-client";
import { ToastProvider } from "@connect/ui-web";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  fetchMfa: vi.fn(),
  startAuthenticator: vi.fn(),
  confirmAuthenticator: vi.fn(),
  replaceRecoveryCodes: vi.fn(),
  turnOffAuthenticator: vi.fn(),
  fetchPasskeys: vi.fn(() => Promise.resolve({ passkeys: [] })),
}));
vi.mock("./api", async (original) => {
  const actual = await original<typeof import("./api")>();
  return { ...actual, ...api };
});
vi.mock("../../app/session", () => ({
  useSession: () => ({ session: { user: { id: "u", email: "pat@example.com", full_name: "Pat" } } }),
}));

import { SecurityPage } from "./SecurityPage";

function show() {
  render(
    <ToastProvider>
      <SecurityPage />
    </ToastProvider>,
  );
}

const CODES = Array.from({ length: 10 }, (_, index) => `abcde-fgh${index}k`);

afterEach(() => vi.clearAllMocks());

describe("SecurityPage", () => {
  it("turns two-step sign-in on with a scanned code and shows the recovery codes once", async () => {
    api.fetchMfa.mockResolvedValue({ authenticator: false, recovery_codes_left: 0 });
    api.startAuthenticator.mockResolvedValue({
      key: "ABCD EFGH IJKL MNOP",
      uri: "otpauth://totp/Connect%20Answer:pat@example.com?secret=ABCDEFGHIJKLMNOP&issuer=Connect%20Answer",
    });
    api.confirmAuthenticator.mockResolvedValue({ recovery_codes: CODES });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Turn on two-step sign-in" }));
    expect(await screen.findByRole("img", { name: "QR code for your authenticator app" })).toBeTruthy();
    expect(screen.getByText("ABCD EFGH IJKL MNOP")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Code from your app"), { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "Turn on" }));
    await waitFor(() => expect(api.confirmAuthenticator).toHaveBeenCalledWith("123456"));
    const list = await screen.findByRole("list", { name: "Recovery codes" });
    expect(list.querySelectorAll("li")).toHaveLength(10);
    fireEvent.click(screen.getByRole("button", { name: "I've saved them" }));
    expect(await screen.findByText("Two-step sign-in is on.")).toBeTruthy();
    expect(screen.queryByRole("list", { name: "Recovery codes" })).toBeNull();
  });

  it("shows the API's answer when the first code is wrong", async () => {
    api.fetchMfa.mockResolvedValue({ authenticator: false, recovery_codes_left: 0 });
    api.startAuthenticator.mockResolvedValue({ key: "ABCD", uri: "otpauth://totp/x?secret=ABCD" });
    api.confirmAuthenticator.mockRejectedValue(new ApiError(400, "invalid_code", "That code is not right."));
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Turn on two-step sign-in" }));
    fireEvent.change(await screen.findByLabelText("Code from your app"), { target: { value: "000000" } });
    fireEvent.click(screen.getByRole("button", { name: "Turn on" }));
    expect(await screen.findByText(/Two-step sign-in was not turned on. That code is not right/)).toBeTruthy();
    // The code stays so it can be fixed. A wrong code fails again, so there is no "Try again".
    expect((screen.getByLabelText("Code from your app") as HTMLInputElement).value).toBe("000000");
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("turns it off with a current code", async () => {
    api.fetchMfa.mockResolvedValue({ authenticator: true, recovery_codes_left: 7 });
    api.turnOffAuthenticator.mockResolvedValue({ authenticator: false, recovery_codes_left: 0 });
    show();
    expect(await screen.findByText("On. 7 of 10 recovery codes left.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Turn off" }));
    fireEvent.change(screen.getByLabelText("Code"), { target: { value: "654321" } });
    fireEvent.click(screen.getByRole("button", { name: "Turn off" }));
    await waitFor(() => expect(api.turnOffAuthenticator).toHaveBeenCalledWith("654321"));
    expect(await screen.findByText(/Two-step sign-in is off/)).toBeTruthy();
  });
});

import { ApiError } from "@connect/api-client";
import { ToastProvider } from "@connect/ui-web";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  fetchPasskeys: vi.fn(),
  passkeyCreationOptions: vi.fn(),
  addPasskey: vi.fn(),
  removePasskey: vi.fn(),
}));
const device = vi.hoisted(() => ({ createPasskey: vi.fn(), supported: true }));
vi.mock("./api", async (original) => {
  const actual = await original<typeof import("./api")>();
  return { ...actual, ...api };
});
vi.mock("@connect/auth-core", async (original) => {
  const actual = await original<typeof import("@connect/auth-core")>();
  return { ...actual, createPasskey: device.createPasskey, passkeysSupported: () => device.supported };
});

import { PasskeysSection } from "./PasskeysSection";

function show(authenticatorOn: boolean) {
  render(
    <ToastProvider>
      <PasskeysSection authenticatorOn={authenticatorOn} />
    </ToastProvider>,
  );
}

const LAPTOP = {
  id: "p1",
  name: "Work laptop",
  synced: true,
  created_at: "2026-11-02T10:00:00Z",
  last_used_at: null,
};

afterEach(() => {
  vi.clearAllMocks();
  device.supported = true;
});

describe("PasskeysSection", () => {
  it("adds a passkey made on this device", async () => {
    api.fetchPasskeys.mockResolvedValue({ passkeys: [] });
    api.passkeyCreationOptions.mockResolvedValue({ options: { challenge: "abc" } });
    device.createPasskey.mockResolvedValue({ id: "cred" });
    api.addPasskey.mockResolvedValue(LAPTOP);
    show(false);
    fireEvent.click(await screen.findByRole("button", { name: "Add a passkey" }));
    expect(screen.queryByLabelText("Code from your authenticator app")).toBeNull();
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Work laptop" } });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    await waitFor(() =>
      expect(api.addPasskey).toHaveBeenCalledWith({ name: "Work laptop", credential: { id: "cred" }, code: "" }),
    );
    expect(device.createPasskey).toHaveBeenCalledWith({ challenge: "abc" });
    const list = await screen.findByRole("list", { name: "Your passkeys" });
    expect(within(list).getByText("Work laptop")).toBeTruthy();
    expect(await screen.findByText(/Passkey "Work laptop" added/)).toBeTruthy();
  });

  it("asks for the authenticator code when two-step sign-in is on", async () => {
    api.fetchPasskeys.mockResolvedValue({ passkeys: [] });
    api.passkeyCreationOptions.mockResolvedValue({ options: {} });
    device.createPasskey.mockResolvedValue({ id: "cred" });
    api.addPasskey.mockResolvedValue(LAPTOP);
    show(true);
    fireEvent.click(await screen.findByRole("button", { name: "Add a passkey" }));
    const save = screen.getByRole("button", { name: "Continue" }) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Code from your authenticator app"), { target: { value: "123456" } });
    fireEvent.click(save);
    await waitFor(() => expect(api.addPasskey).toHaveBeenCalledWith(expect.objectContaining({ code: "123456" })));
  });

  it("says plainly when the device prompt is cancelled", async () => {
    api.fetchPasskeys.mockResolvedValue({ passkeys: [] });
    api.passkeyCreationOptions.mockResolvedValue({ options: {} });
    device.createPasskey.mockRejectedValue(new DOMException("cancelled", "NotAllowedError"));
    show(false);
    fireEvent.click(await screen.findByRole("button", { name: "Add a passkey" }));
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(
      await screen.findByText("The passkey wasn't saved. Your device was closed or the request was cancelled."),
    ).toBeTruthy();
    expect(api.addPasskey).not.toHaveBeenCalled();
  });

  it("keeps the form when saving fails and can try again", async () => {
    api.fetchPasskeys.mockResolvedValue({ passkeys: [] });
    api.passkeyCreationOptions.mockResolvedValue({ options: {} });
    device.createPasskey.mockResolvedValue({ id: "cred" });
    api.addPasskey
      .mockRejectedValueOnce(new ApiError(503, "unavailable", "The server is busy."))
      .mockResolvedValueOnce(LAPTOP);
    show(false);
    fireEvent.click(await screen.findByRole("button", { name: "Add a passkey" }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Work laptop" } });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByText(/The passkey wasn't saved. The server is busy/)).toBeTruthy();
    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe("Work laptop");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText(/Passkey "Work laptop" added/)).toBeTruthy();
    expect(api.addPasskey).toHaveBeenCalledTimes(2);
  });

  it("removes a passkey after a second click", async () => {
    api.fetchPasskeys.mockResolvedValue({ passkeys: [LAPTOP] });
    api.removePasskey.mockResolvedValue(undefined);
    show(false);
    expect(await screen.findByText(/Synced with your account · Added/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Remove Work laptop" }));
    expect(api.removePasskey).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(api.removePasskey).toHaveBeenCalledWith("p1"));
    expect(await screen.findByText(/removed/)).toBeTruthy();
    expect(screen.queryByRole("list", { name: "Your passkeys" })).toBeNull();
  });

  it("explains when the browser can't make passkeys", async () => {
    device.supported = false;
    api.fetchPasskeys.mockResolvedValue({ passkeys: [] });
    show(false);
    expect(await screen.findByText(/This browser can't make passkeys/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Add a passkey" })).toBeNull();
  });
});

import { ApiError } from "@connect/api-client";
import { ToastProvider } from "@connect/ui-web";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ fetchBilling: vi.fn(), saveBillingCard: vi.fn() }));
vi.mock("./api", async (original) => {
  const actual = await original<typeof import("./api")>();
  return { ...actual, ...api };
});
vi.mock("../../app/WorkspaceContext", () => ({
  useWorkspace: () => ({ tenant: { id: "t1", name: "Acme" }, canManage: true }),
}));

import type { Billing } from "./api";
import { BillingPage } from "./BillingPage";

const BILLING: Billing = {
  subscription: null,
  card: null,
  invoices: [],
  card_form: { enabled: true, public_key: "pub", url: "https://pay.test" },
} as unknown as Billing;

/** Stands in for FluidPay's card form: pressing Save hands back a token. */
class FakeTokenizer {
  private readonly done: (response: { status: string; token?: string }) => void;
  constructor(options: { submission: (response: { status: string; token?: string }) => void }) {
    this.done = options.submission;
  }
  submit() {
    this.done({ status: "success", token: "tok_1" });
  }
}

function show() {
  render(
    <ToastProvider>
      <BillingPage />
    </ToastProvider>,
  );
}

beforeEach(() => {
  window.Tokenizer = FakeTokenizer as unknown as typeof window.Tokenizer;
});
afterEach(() => {
  vi.clearAllMocks();
  delete window.Tokenizer;
});

async function enterCard() {
  fireEvent.click(await screen.findByRole("button", { name: "Add a card" }));
  const save = await screen.findByRole("button", { name: "Save card" });
  await waitFor(() => expect((save as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(save);
}

describe("BillingPage", () => {
  it("saves a card and names it in a toast", async () => {
    api.fetchBilling.mockResolvedValue(BILLING);
    api.saveBillingCard.mockResolvedValue({
      ...BILLING,
      card: { brand: "visa", last4: "4242", expires: "12/30" },
    });
    show();
    await enterCard();
    expect(await screen.findByText("Your card ending in 4242 was saved.")).toBeTruthy();
    expect(api.saveBillingCard).toHaveBeenCalledWith("t1", "tok_1");
  });

  it("says when the card was not saved, without offering to send the same card again", async () => {
    api.fetchBilling.mockResolvedValue(BILLING);
    api.saveBillingCard.mockRejectedValue(new ApiError(402, "card_declined", "The card was declined."));
    show();
    await enterCard();
    expect(await screen.findByText(/Your card was not saved\. The card was declined/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    // The card form stays open so the person can enter the card again.
    expect(screen.getByRole("button", { name: "Save card" })).toBeTruthy();
  });

  it("says inline when billing doesn't load, and loads it again", async () => {
    api.fetchBilling
      .mockRejectedValueOnce(new ApiError(503, "unavailable", "The server is busy."))
      .mockResolvedValueOnce(BILLING);
    show();
    expect(await screen.findByText(/Billing didn't load\. The server is busy/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("No card saved.")).toBeTruthy();
  });
});

import { ApiError } from "@connect/api-client";
import { ToastProvider } from "@connect/ui-web";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ fetchOnboarding: vi.fn(), skipSection: vi.fn(), requestGoLive: vi.fn() }));
vi.mock("./api", async (original) => {
  const actual = await original<typeof import("./api")>();
  return { ...actual, ...api };
});
vi.mock("../../app/WorkspaceContext", () => ({
  useWorkspace: () => ({ tenant: { id: "t1", name: "Acme" }, canManage: true }),
}));

import type { Onboarding } from "./api";
import { OnboardingPage } from "./OnboardingPage";

function onboarding(overrides: Partial<Onboarding> = {}): Onboarding {
  return {
    tenant_id: "t1",
    name: "Acme",
    code: "ACME",
    organization_type_label: "Distributor",
    medical: false,
    lifecycle_status: "onboarding",
    your_role: "owner",
    can_manage: true,
    percent: 50,
    completed: 1,
    total: 2,
    can_request_go_live: true,
    sections: [
      {
        key: "organization_profile",
        title: "Organization profile",
        description: "Name and address.",
        status: "completed",
        required: true,
        skippable: false,
      },
      {
        key: "branches",
        title: "Branches",
        description: "Your offices.",
        status: "pending",
        required: false,
        skippable: true,
      },
    ],
    ...overrides,
  };
}

function show() {
  render(
    <ToastProvider>
      <MemoryRouter>
        <OnboardingPage />
      </MemoryRouter>
    </ToastProvider>,
  );
}

afterEach(() => vi.clearAllMocks());

describe("OnboardingPage", () => {
  it("skips a step and says so in a toast", async () => {
    api.fetchOnboarding.mockResolvedValue(onboarding());
    const skipped = onboarding();
    skipped.sections[1] = { ...skipped.sections[1]!, status: "skipped" };
    api.skipSection.mockResolvedValue(skipped);
    show();
    fireEvent.click(await screen.findByRole("button", { name: /^Skip\s*Branches$/ }));
    expect(await screen.findByText("Add your offices skipped.")).toBeTruthy();
    expect(api.skipSection).toHaveBeenCalledWith("t1", "branches");
  });

  it("says when go-live was not requested, and can try again", async () => {
    api.fetchOnboarding.mockResolvedValue(onboarding());
    api.requestGoLive
      .mockRejectedValueOnce(new ApiError(503, "unavailable", "The server is busy."))
      .mockResolvedValueOnce(onboarding({ lifecycle_status: "pending_approval" }));
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Request go-live" }));
    expect(await screen.findByText(/Your go-live request was not sent\. The server is busy/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(api.requestGoLive).toHaveBeenCalledTimes(2));
    expect(await screen.findByText("Your organization was sent to our team for approval.")).toBeTruthy();
  });

  it("says inline when the setup doesn't load, and loads it again", async () => {
    api.fetchOnboarding
      .mockRejectedValueOnce(new ApiError(503, "unavailable", "The server is busy."))
      .mockResolvedValueOnce(onboarding());
    show();
    expect(await screen.findByText(/Your setup didn't load\. The server is busy/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: "Acme" })).toBeTruthy();
  });
});

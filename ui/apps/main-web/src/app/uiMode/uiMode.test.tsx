import { ApiError } from "@connect/api-client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createMemoryRouter, RouterProvider, useLocation } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const ops = vi.hoisted(() => ({
  getPreferencesApiV1MePreferencesGet: vi.fn(),
  savePreferencesApiV1MePreferencesPut: vi.fn(),
  saveOrganizationDefaultsApiV1MePreferencesOrganizationPut: vi.fn(),
}));
vi.mock("@connect/api-contracts", () => ops);
vi.mock("../session", () => ({
  useSession: () => ({ session: { user: { id: "u1", email: "a@example.test", full_name: "Avery" }, tenants: [] } }),
}));

import { loadPreference, readLocal, saveChoice, writeLocal, type UiPreference } from "./preference";
import { UiSwitch } from "./UiSwitch";
import { equivalentPath, useUiModeEntry } from "./useUiMode";

const answer = (effective: string, chosen: string | null = null, organization: string | null = null) => ({
  preferences: [{ key: "ui", chosen, organization_default: organization, effective }],
  can_set_defaults: false,
});
const offline = () => new ApiError(0, "network_error", "offline");

beforeEach(() => window.localStorage.clear());
afterEach(() => vi.clearAllMocks());

describe("the person's look, kept on the server with a copy here", () => {
  it("reads the server and keeps a copy", async () => {
    ops.getPreferencesApiV1MePreferencesGet.mockResolvedValue(answer("classic", null, "classic"));
    const found = await loadPreference("u1");
    expect(found).toMatchObject({ mode: "classic", chosen: null, organizationDefault: "classic", offline: false });
    expect(readLocal("u1")).toEqual({ mode: "classic", chosen: null, pending: false });
  });

  it("falls back to this browser's copy when the server cannot be reached", async () => {
    writeLocal("u1", { mode: "classic", chosen: "classic" });
    ops.getPreferencesApiV1MePreferencesGet.mockRejectedValue(offline());
    expect(await loadPreference("u1")).toMatchObject({ mode: "classic", offline: true });
  });

  it("keeps a choice made offline and sends it at the next load", async () => {
    const current: UiPreference = { mode: "new", chosen: null, organizationDefault: null, canSetDefault: false, offline: false };
    ops.savePreferencesApiV1MePreferencesPut.mockRejectedValueOnce(offline());
    expect(await saveChoice("u1", "classic", current)).toMatchObject({ mode: "classic", offline: true });
    expect(readLocal("u1")).toMatchObject({ mode: "classic", pending: true });

    ops.savePreferencesApiV1MePreferencesPut.mockResolvedValueOnce(answer("classic", "classic"));
    await loadPreference("u1");
    expect(ops.savePreferencesApiV1MePreferencesPut).toHaveBeenLastCalledWith({ ui: "classic" });
    expect(ops.getPreferencesApiV1MePreferencesGet).not.toHaveBeenCalled();
    expect(readLocal("u1")?.pending).toBe(false);
  });

  it("puts the old choice back when the server refuses the new one", async () => {
    const current: UiPreference = { mode: "new", chosen: "new", organizationDefault: null, canSetDefault: false, offline: false };
    ops.savePreferencesApiV1MePreferencesPut.mockRejectedValueOnce(new ApiError(400, "validation_error", "no"));
    await expect(saveChoice("u1", "classic", current)).rejects.toThrow("no");
    expect(readLocal("u1")).toMatchObject({ mode: "new", chosen: "new" });
  });
});

function Where() {
  const { pathname } = useLocation();
  return <output aria-label="path">{pathname}</output>;
}

function NewShell() {
  useUiModeEntry("new");
  return (
    <>
      <UiSwitch shell="new" />
      <Where />
    </>
  );
}

function ClassicShell() {
  useUiModeEntry("classic");
  return (
    <>
      <UiSwitch shell="classic" />
      <Where />
    </>
  );
}

function show(path: string) {
  const router = createMemoryRouter(
    [
      { path: "/app/*", element: <NewShell /> },
      { path: "/classic/*", element: <ClassicShell /> },
    ],
    { initialEntries: [path] },
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
}

const path = () => screen.getByLabelText("path").textContent;

describe("the New look switch", () => {
  it("is on in the new look; switching saves classic and opens the same order there", async () => {
    ops.getPreferencesApiV1MePreferencesGet.mockResolvedValue(answer("new"));
    ops.savePreferencesApiV1MePreferencesPut.mockResolvedValue(answer("classic", "classic"));
    show("/app/orders/o-7");
    const toggle = screen.getByRole("switch", { name: "New look" });
    expect(toggle.getAttribute("aria-checked")).toBe("true");
    fireEvent.click(toggle);
    await waitFor(() => expect(path()).toBe("/classic/dashboard/user/orders/o-7"));
    expect(ops.savePreferencesApiV1MePreferencesPut).toHaveBeenCalledWith({ ui: "classic" });
    expect(screen.getByRole("switch", { name: "New look" }).getAttribute("aria-checked")).toBe("false");
  });

  it("opens the other look's home page when there is no equivalent", async () => {
    ops.getPreferencesApiV1MePreferencesGet.mockResolvedValue(answer("classic", "classic"));
    ops.savePreferencesApiV1MePreferencesPut.mockResolvedValue(answer("new", "new"));
    show("/classic/product-tour");
    fireEvent.click(screen.getByRole("switch", { name: "New look" }));
    await waitFor(() => expect(path()).toBe("/app"));
    expect(equivalentPath("classic", "/app/workflows")).toBe("/classic/dashboard/user");
  });

  it("sends a person who chose classic to the same page there when they open the new look", async () => {
    ops.getPreferencesApiV1MePreferencesGet.mockResolvedValue(answer("classic", null, "classic"));
    show("/app/orders/c-1");
    await waitFor(() => expect(path()).toBe("/classic/dashboard/user/orders/c-1"));
  });

  it("leaves a page with no classic equivalent where it is", async () => {
    ops.getPreferencesApiV1MePreferencesGet.mockResolvedValue(answer("classic", "classic"));
    show("/app/workflows");
    await waitFor(() => expect(ops.getPreferencesApiV1MePreferencesGet).toHaveBeenCalled());
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(path()).toBe("/app/workflows");
  });
});

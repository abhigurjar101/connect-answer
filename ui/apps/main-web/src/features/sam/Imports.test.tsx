import { ToastProvider } from "@connect/ui-web";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  fetchImports: vi.fn(),
  fetchImport: vi.fn(),
  previewImport: vi.fn(),
  applyImport: vi.fn(),
  fetchOrgs: vi.fn(),
  fetchBlockedDomains: vi.fn(),
  setOrgDoNotContact: vi.fn(),
  setDomainDoNotContact: vi.fn(),
}));
vi.mock("./importsApi", async (original) => {
  const actual = await original<typeof import("./importsApi")>();
  return { ...actual, ...api };
});
vi.mock("../../app/WorkspaceContext", () => ({ useWorkspace: () => ({ tenant: { id: "t1" } }) }));

import type { DiffItem, ImportBatch } from "./importsApi";
import { ImportsView } from "./ImportsView";

function item(changes: Partial<DiffItem>): DiffItem {
  return {
    key: "row:2",
    kind: "new",
    email: "harper@hospital-h.example.test",
    name: "Harper Dalton",
    org: "Hospital H",
    reason: "Not in Sam's list yet.",
    can_apply: true,
    lead_id: null,
    row: 2,
    changes: [],
    moved: "",
    applied: false,
    ...changes,
  };
}

const groups = [
  { kind: "new", name: "New people", count: 1, can_apply: true },
  { kind: "changed", name: "Changed details", count: 0, can_apply: true },
  { kind: "now_eligible", name: "Now ready to email", count: 0, can_apply: true },
  { kind: "conflict", name: "Needs your decision", count: 2, can_apply: true },
  { kind: "stopped", name: "Stays stopped", count: 1, can_apply: false },
  { kind: "missing", name: "Not in this file", count: 1, can_apply: false },
] as ImportBatch["groups"];

const batch: ImportBatch = {
  id: "b1",
  origin: "imports",
  origin_name: "Imports",
  filename: "weekly (revised).csv",
  state: "preview",
  created_at: "2026-12-08T14:00:00Z",
  applied_at: null,
  source_name: "Weekly list",
  profile_used: true,
  campaign_id: null,
  counts: { new: 1, conflict: 2, stopped: 1, missing: 1 },
  headers: ["Name", "Email"],
  mapping: ["full_name", "email"],
  structure_note: "",
  groups,
  items: [
    item({ moved: "Listed at Hospital A and at Hospital H." }),
    item({
      key: "row:3",
      kind: "conflict",
      email: "avery@hospital-a.example.test",
      name: "Avery Abbot",
      org: "Hospital A",
      lead_id: "l1",
      reason: 'Job title is "VP DME" in the file; Sam has "DME Director".',
      changes: [{ field: "title", label: "Job title", before: "DME Director", after: "VP DME" }],
    }),
    item({
      key: "row:4",
      kind: "conflict",
      email: "emery@hospital-e.example.test",
      name: "Emery Foster",
      lead_id: "l2",
      can_apply: false,
      reason: "The file has a new address for someone Sam is already emailing.",
    }),
    item({
      key: "row:5",
      kind: "stopped",
      email: "drew@hospital-d.example.test",
      name: "Drew Vance",
      can_apply: false,
      reason: "Unsubscribed. Sam never writes to them again.",
    }),
    item({
      key: "lead:l9",
      kind: "missing",
      email: "casey@hospital-c.example.test",
      name: "Casey Oakes",
      can_apply: false,
      reason: "In the last file from this source but not in this one.",
    }),
  ],
};

function renderView() {
  return render(
    <ToastProvider>
      <ImportsView />
    </ToastProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("Imports", () => {
  it("lists every upload, opens a comparison and applies the chosen groups and rows", async () => {
    api.fetchImports.mockResolvedValue({ items: [{ ...batch, items: [] }], fields: ["email", "full_name"] });
    api.fetchImport.mockResolvedValue(batch);
    api.fetchOrgs.mockResolvedValue({
      items: [{ id: "o1", name: "Hospital A", domain: "hospital-a.example.test", do_not_contact: false, people: 2 }],
      total: 1,
    });
    api.fetchBlockedDomains.mockResolvedValue([]);
    api.applyImport.mockResolvedValue({ ...batch, state: "applied", applied_at: "2026-12-08T14:05:00Z", counts: { applied_new: 1, applied_conflict: 1 } });
    renderView();

    fireEvent.click(await screen.findByRole("button", { name: /Open: weekly \(revised\)\.csv/ }));
    await screen.findByText("Read with the saved columns for “Weekly list”.");
    const fresh = screen.getByRole("region", { name: "New people" });
    expect(within(fresh).getByText("May have moved")).toBeTruthy();
    const conflicts = screen.getByRole("region", { name: "Needs your decision" });
    expect(within(conflicts).getAllByText(/DME Director/).length).toBeGreaterThan(0);
    // A new address for someone being emailed cannot be applied.
    expect(within(conflicts).queryByRole("checkbox", { name: "Apply emery@hospital-e.example.test" })).toBeNull();
    // Stopped and missing people are shown, with nothing to tick.
    const stopped = screen.getByRole("region", { name: "Stays stopped" });
    expect(within(stopped).getByText("Unsubscribed. Sam never writes to them again.")).toBeTruthy();
    expect(within(stopped).queryByRole("checkbox")).toBeNull();
    expect(within(screen.getByRole("region", { name: "Not in this file" })).getByText("Casey Oakes")).toBeTruthy();

    const apply = screen.getByRole("button", { name: /Apply 0 chosen rows/ }) as HTMLButtonElement;
    expect(apply.disabled).toBe(true);
    fireEvent.click(within(fresh).getByRole("checkbox", { name: "Apply all 1" }));
    fireEvent.click(within(conflicts).getByRole("checkbox", { name: "Apply avery@hospital-a.example.test" }));
    fireEvent.click(screen.getByRole("button", { name: /Apply 2 chosen rows/ }));
    await waitFor(() => expect(api.applyImport).toHaveBeenCalledWith("t1", "b1", ["new"], ["row:3"]));
    expect(await screen.findByText(/Applied 2 rows\. Nothing was sent\./)).toBeTruthy();
  });

  it("stops a whole organization", async () => {
    api.fetchImports.mockResolvedValue({ items: [], fields: [] });
    api.fetchOrgs.mockResolvedValue({
      items: [{ id: "o1", name: "Hospital A", domain: "hospital-a.example.test", do_not_contact: false, people: 2 }],
      total: 1,
    });
    api.fetchBlockedDomains.mockResolvedValue([]);
    api.setOrgDoNotContact.mockResolvedValue({});
    renderView();
    await screen.findByText("hospital-a.example.test");
    fireEvent.click(screen.getByRole("button", { name: /Stop\s*Hospital A/ }));
    await waitFor(() => expect(api.setOrgDoNotContact).toHaveBeenCalledWith("t1", "o1", true));
    expect(await screen.findByText("Sam will not write to anyone at Hospital A.")).toBeTruthy();
  });
});

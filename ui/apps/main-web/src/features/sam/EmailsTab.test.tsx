import { ApiError } from "@connect/api-client";
import { ToastProvider } from "@connect/ui-web";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  fetchEmails: vi.fn(),
  addEmail: vi.fn(),
  updateEmail: vi.fn(),
  makeDefaultEmail: vi.fn(),
  deleteEmail: vi.fn(),
  previewEmail: vi.fn(),
  draftEmail: vi.fn(),
  saveSamSettings: vi.fn(),
}));
vi.mock("./api", async (original) => {
  const actual = await original<typeof import("./api")>();
  return { ...actual, ...api };
});
vi.mock("./FollowUps", () => ({ FollowUps: () => null }));
vi.mock("../../app/WorkspaceContext", () => ({ useWorkspace: () => ({ tenant: { id: "t1" } }) }));

import type { SamOverview, SavedEmail, SavedEmails } from "./api";
import { EmailsTab } from "./EmailsTab";

const MAIN: SavedEmail = {
  id: "e1",
  name: "Main email",
  subject: "Next-day delivery for {{company}}",
  body: "Hi {{firstName|there}}, we deliver tomorrow.",
  is_default: true,
  updated_at: "2026-11-18T15:00:00Z",
};
const SECOND: SavedEmail = { ...MAIN, id: "e2", name: "Clinics", subject: "For clinics", is_default: false };

function list(items: SavedEmail[]): SavedEmails {
  return { items, max_templates: 5, merge_fields: ["firstName", "company"], max_words: 150, max_chars: 1200, max_subject: 120 };
}

const sam = { settings: null, can_manage: true } as unknown as SamOverview;

function show() {
  render(
    <ToastProvider>
      <EmailsTab sam={sam} onChanged={vi.fn()} onSaved={vi.fn()} />
    </ToastProvider>,
  );
}

afterEach(() => vi.clearAllMocks());

describe("EmailsTab", () => {
  it("lists every saved email with its subject, length and default", async () => {
    api.fetchEmails.mockResolvedValue(list([MAIN, SECOND]));
    show();
    const table = await screen.findByRole("table");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(2);
    expect(within(rows[0]!).getByText("Main email")).toBeTruthy();
    expect(within(rows[0]!).getByText("Default")).toBeTruthy();
    expect(within(rows[0]!).getByText(MAIN.subject)).toBeTruthy();
    expect(within(rows[0]!).getByText("5 words")).toBeTruthy();
    expect(within(rows[1]!).getByRole("button", { name: "Make Clinics the default" })).toBeTruthy();
    expect(screen.getByText("2 of 5", { exact: false })).toBeTruthy();
  });

  it("saves an edited email, says so in a toast, and goes back to the list", async () => {
    api.fetchEmails.mockResolvedValueOnce(list([MAIN])).mockResolvedValueOnce(list([{ ...MAIN, subject: "New subject" }]));
    api.previewEmail.mockResolvedValue({ subject: "s", body: "b", missing: [] });
    api.updateEmail.mockResolvedValue({ ...MAIN, subject: "New subject" });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Edit Main email" }));
    fireEvent.change(screen.getByLabelText("Subject"), { target: { value: "New subject" } });
    fireEvent.click(screen.getByRole("button", { name: "Save email" }));
    await waitFor(() =>
      expect(api.updateEmail).toHaveBeenCalledWith("t1", "e1", { name: "Main email", subject: "New subject", body: MAIN.body }),
    );
    expect(await screen.findByText('"Main email" saved.')).toBeTruthy();
    expect(await screen.findByRole("table")).toBeTruthy();
    expect(screen.getByText("New subject")).toBeTruthy();
  });

  it("keeps the editor and what was typed when saving fails, and can try again", async () => {
    api.fetchEmails.mockResolvedValue(list([]));
    api.addEmail
      .mockRejectedValueOnce(new ApiError(503, "unavailable", "The server is busy. Try again in a minute."))
      .mockResolvedValueOnce({ ...MAIN, id: "e9" });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "New email" }));
    fireEvent.change(screen.getByLabelText("Subject"), { target: { value: "Hello" } });
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "Short message" } });
    fireEvent.click(screen.getByRole("button", { name: "Save email" }));
    const alert = (await screen.findByText(/"Main email" was not saved\./)).closest("[data-sonner-toast]") as HTMLElement;
    expect(alert.textContent).toContain("The server is busy");
    expect((screen.getByLabelText("Subject") as HTMLInputElement).value).toBe("Hello");
    expect((screen.getByLabelText("Message") as HTMLTextAreaElement).value).toBe("Short message");

    fireEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await screen.findByText('"Main email" saved.')).toBeTruthy();
    expect(api.addEmail).toHaveBeenCalledTimes(2);
  });

  it("offers to try again when the list itself does not load", async () => {
    api.fetchEmails.mockRejectedValueOnce(new Error("Network down")).mockResolvedValueOnce(list([MAIN]));
    show();
    expect(await screen.findByText(/didn't load/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("table")).toBeTruthy();
  });
});

import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ConsentEvent } from "../../../../features/contacts/consentApi";

// The session is written out here: importing it from ../shared/testing inside this factory
// waits on itself (that file imports the session through WorkspaceContext) and the run hangs.
vi.mock("../../../../app/session", () => ({
  useSession: () => ({
    session: {
      user: { id: "u1", email: "avery@example.test", full_name: "Avery Example" },
      tenants: [{ id: "t1", name: "Example Medical", role: "owner", lifecycle_status: "active" }],
    },
    signOut: () => undefined,
  }),
}));
const consent = vi.hoisted(() => ({
  fetchConsentEvents: vi.fn(),
  fetchContactPermission: vi.fn(),
  recordConsentEvent: vi.fn(),
  revokeConsentEvent: vi.fn(),
}));
vi.mock("../../../../features/contacts/consentApi", async (original) => ({
  ...(await original<typeof import("../../../../features/contacts/consentApi")>()),
  ...consent,
}));

import { showClassic } from "../shared/testing";
import { ConsentSection } from "./tabs/ConsentSection";

/** Synthetic data only. */
const given: ConsentEvent = {
  id: "e1",
  contact_id: "c1",
  channel: "email",
  purpose: "order_updates",
  action: "given",
  source: "portal",
  given_at: "2026-11-20T15:00:00Z",
  recorded_at: "2026-11-20T15:01:00Z",
  recorded_by: "u1",
  wording_text: "",
  wording_version: "portal-v2",
  evidence_document_id: null,
  evidence_recording_ref: "",
  organization: "",
  address: "",
  ai_disclosure: false,
  recording_consent: false,
  note: "",
  module: "",
  revoked_at: null,
  revoked_how: "",
  revoked_by: null,
  active: true,
};

afterEach(() => {
  vi.clearAllMocks();
});

describe("Contact Permission on the old patient page", () => {
  it("lists who may be contacted and the consent history, and revokes a consent", async () => {
    consent.fetchConsentEvents.mockResolvedValue([given]);
    consent.fetchContactPermission.mockResolvedValue([
      {
        channel: "email",
        purpose: "order_updates",
        allowed: true,
        rule: "consent_event",
        reason: "consent to email for order updates (patient portal, wording portal-v2, 2026-11-20)",
        consent_event_id: "e1",
        ai_disclosure: false,
        recording_consent: false,
      },
    ]);
    consent.revokeConsentEvent.mockResolvedValue({ ...given, active: false, revoked_at: "2026-12-01T10:00:00Z", revoked_how: "paper" });
    showClassic(<ConsentSection contactId="c1" canChange />);
    const may = await screen.findByRole("table", { name: "May contact" });
    expect(within(may).getByText(/patient portal, wording portal-v2/)).toBeTruthy();
    const history = await screen.findByRole("table", { name: "Consent history" });
    expect(within(history).getByText("Patient portal")).toBeTruthy();
    expect(within(history).getByText("In force")).toBeTruthy();
    fireEvent.click(within(history).getByRole("button", { name: "Revoke" }));
    const dialog = screen.getByRole("dialog", { name: "Revoke Consent" });
    fireEvent.change(within(dialog).getByLabelText(/How the patient withdrew/), { target: { value: "paper" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Revoke" }));
    await waitFor(() => expect(consent.revokeConsentEvent).toHaveBeenCalledWith("t1", "c1", "e1", "paper"));
  });

  it("records a withdrawal for every purpose on a channel", async () => {
    consent.fetchConsentEvents.mockResolvedValue([]);
    consent.fetchContactPermission.mockResolvedValue([]);
    consent.recordConsentEvent.mockResolvedValue({ ...given, action: "revoked", purpose: "all", active: false });
    showClassic(<ConsentSection contactId="c1" canChange />);
    fireEvent.click(await screen.findByRole("button", { name: "Record Consent" }));
    const dialog = screen.getByRole("dialog", { name: "Record Consent" });
    fireEvent.change(within(dialog).getByLabelText("What Happened"), { target: { value: "revoked" } });
    fireEvent.change(within(dialog).getByLabelText("Purpose"), { target: { value: "all" } });
    fireEvent.change(within(dialog).getByLabelText(/Source/), { target: { value: "phone" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(consent.recordConsentEvent).toHaveBeenCalled());
    const [, , body] = consent.recordConsentEvent.mock.calls[0] as [string, string, Record<string, unknown>];
    expect(body).toMatchObject({ action: "revoked", purpose: "all", channel: "text", source: "phone", wording_version: "" });
  });

  it("offers no changes to a person who may only look", async () => {
    consent.fetchConsentEvents.mockResolvedValue([given]);
    consent.fetchContactPermission.mockResolvedValue([]);
    showClassic(<ConsentSection contactId="c1" canChange={false} />);
    await screen.findByText("In force");
    expect(screen.queryByRole("button", { name: "Record Consent" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Revoke" })).toBeNull();
  });
});

import { screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("../../app/session", () => ({
  useSession: () => ({
    session: {
      user: { id: "u1", email: "avery@example.test", full_name: "Avery Example" },
      tenants: [{ id: "t1", name: "Example Medical", role: "member", lifecycle_status: "active" }],
    },
    signOut: vi.fn(),
  }),
}));

import { useClassicAccess } from "../components";
import { stubAccess } from "../modules/patients-orders/shared/accessStub";
import { showClassic } from "../modules/patients-orders/shared/testing";

function Probe() {
  const access = useClassicAccess();
  const word = (code: "orders.see" | "orders.change" | "contacts.see" | "billing.see") =>
    access.canWrite(code) ? "write" : access.can(code) ? "read" : "denied";
  return (
    <ul>
      <li>orders.see={word("orders.see")}</li>
      <li>orders.change={word("orders.change")}</li>
      <li>contacts.see={word("contacts.see")}</li>
      <li>billing.see={word("billing.see")}</li>
    </ul>
  );
}

afterEach(() => vi.unstubAllGlobals());

describe("useClassicAccess reads the person's own snapshot (D49 slice 2)", () => {
  it("maps read and write from GET /auth/me/access and denies every absent code", async () => {
    const asked = stubAccess({ "orders.see": "read", "orders.change": "write", "contacts.see": "write" });
    showClassic(<Probe />);
    expect(await screen.findByText("orders.see=read")).toBeTruthy();
    expect(screen.getByText("orders.change=write")).toBeTruthy();
    expect(screen.getByText("contacts.see=write")).toBeTruthy();
    // Absent is a deny, not "show everything" (the old fallback when the sheet was unreadable).
    expect(screen.getByText("billing.see=denied")).toBeTruthy();
    const urls = asked.mock.calls.map(([input]) => String(input));
    expect(urls.some((url) => url.endsWith("/bff/api/auth/me/access"))).toBe(true);
  });

  it("an empty snapshot denies everything", async () => {
    const asked = stubAccess({});
    showClassic(<Probe />);
    expect(await screen.findByText("orders.see=denied")).toBeTruthy();
    expect(screen.getByText("contacts.see=denied")).toBeTruthy();
    expect(asked).toHaveBeenCalled();
  });
});

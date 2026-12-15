import { screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("./session", () => ({
  useSession: () => ({
    session: {
      user: { id: "u1", email: "avery@example.test", full_name: "Avery Example" },
      tenants: [{ id: "t1", name: "Example Medical", role: "member", lifecycle_status: "active" }],
    },
    signOut: vi.fn(),
  }),
}));

import { stubAccess } from "../classic/modules/patients-orders/shared/accessStub";
import { showClassic } from "../classic/modules/patients-orders/shared/testing";
import { useAccess } from "./access";

function Probe() {
  const access = useAccess();
  return <p>{access.pending ? "loading" : `orders.see=${access.can("orders.see")}`}</p>;
}

afterEach(() => vi.unstubAllGlobals());

describe("useAccess reads GET /auth/me/access (G3)", () => {
  it("shows nothing gated until the snapshot answers, then asks it only once", async () => {
    const asked = stubAccess({ "contacts.see": "read" });
    showClassic(<Probe />);
    expect(screen.getByText("loading")).toBeTruthy();
    // orders.see is absent from the snapshot, so it is denied once known.
    expect(await screen.findByText("orders.see=false")).toBeTruthy();
    const accessCalls = asked.mock.calls.filter(([input]) => String(input).includes("/auth/me/access"));
    expect(accessCalls).toHaveLength(1);
  });
});

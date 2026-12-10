import { ApiError } from "@connect/api-client";
import { isDeclared } from "@connect/permissions";
import { describe, expect, it } from "vitest";

import { NoAccessError, PERMISSION_TEXT, guarded, isNoAccess, noAccessText } from "./access";
import { NoAccessError as IntakeNoAccessError, shared } from "../features/intake/access";

const refused = () => new ApiError(403, "permission_denied", "not allowed", { correlationId: "c-1" });

describe("guarded calls", () => {
  it("turns a refusal for want of the permission into a notice naming it", async () => {
    const caught = await guarded("orders.see", "the orders", () => Promise.reject(refused())).catch((error: unknown) => error);
    expect(isNoAccess(caught)).toBe(true);
    expect((caught as NoAccessError).permission).toBe("orders.see");
    expect((caught as NoAccessError).correlationId).toBe("c-1");
    expect((caught as NoAccessError).message).toBe(
      'You do not have access to the orders. Ask an owner or admin for "Looking up orders, their items, status history and checks" (orders.see).',
    );
  });

  it("passes the answer and any other problem through", async () => {
    await expect(guarded("orders.see", "the orders", () => Promise.resolve(3))).resolves.toBe(3);
    const other = new ApiError(403, "forbidden", "not a member");
    await expect(guarded("orders.see", "the orders", () => Promise.reject(other))).rejects.toBe(other);
  });

  it("refuses a code the catalog does not declare", async () => {
    await expect(guarded("orders.nothing" as never, "x", () => Promise.resolve(1))).rejects.toThrow("not in the permission catalog");
  });

  it("has words for every shared module permission, all declared", () => {
    for (const code of Object.keys(PERMISSION_TEXT)) expect(isDeclared(code)).toBe(true);
    expect(noAccessText("rules.approve", "approving rule sets")).toContain("(rules.approve)");
  });
});

describe("Intake's calls through the general handling", () => {
  it("keeps Intake's own words and error type", async () => {
    const caught = await shared("directory.change", "adding doctors", () => Promise.reject(refused())).catch((error: unknown) => error);
    expect(caught).toBeInstanceOf(IntakeNoAccessError);
    expect(caught).toBeInstanceOf(NoAccessError);
    expect((caught as Error).message).toBe(
      'You do not have access to adding doctors. Ask an owner or admin for "Adding, changing and deactivating doctors and facilities" (directory.change).',
    );
  });
});

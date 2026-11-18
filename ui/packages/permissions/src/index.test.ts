import { describe, expect, it } from "vitest";

import { AccessLevel, hasPermission, isDeclared, levelOf, PERMISSION_CATALOG } from "./index";

describe("hasPermission", () => {
  it("treats a plain list as Read on each code", () => {
    const snapshot = ["audit.read", "tenants.read"];
    expect(hasPermission(snapshot, "audit.read")).toBe(true);
    expect(hasPermission(snapshot, "audit.read", AccessLevel.write)).toBe(false);
    expect(hasPermission(snapshot, "billing.manage")).toBe(false);
  });

  it("reads levels from a map, where deny wins", () => {
    const snapshot = { "users.manage": AccessLevel.write, "audit.read": AccessLevel.deny };
    expect(hasPermission(snapshot, "users.manage", AccessLevel.write)).toBe(true);
    expect(hasPermission(snapshot, "audit.read")).toBe(false);
    expect(levelOf(snapshot, "missing")).toBe(AccessLevel.deny);
  });

  it("denies without a snapshot", () => {
    expect(hasPermission(null, "audit.read")).toBe(false);
  });
});

describe("generated catalog", () => {
  it("is generated from OpenAPI and every entry has a level", () => {
    for (const [code, entry] of Object.entries(PERMISSION_CATALOG) as [string, { level: string }][]) {
      expect(isDeclared(code)).toBe(true);
      expect(["read", "write"]).toContain(entry.level);
    }
    expect(isDeclared("not.a.code")).toBe(false);
  });
});

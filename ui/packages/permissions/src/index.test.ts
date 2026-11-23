import { describe, expect, it } from "vitest";

import {
  AccessLevel,
  hasPermission,
  hasStaffPermission,
  isDeclared,
  levelOf,
  PERMISSION_CATALOG,
} from "./index";

describe("hasPermission", () => {
  it("reads levels from a map, where deny wins", () => {
    const snapshot = {
      "organization.setup": AccessLevel.write,
      "organization.people": AccessLevel.deny,
    };
    expect(hasPermission(snapshot, "organization.setup", AccessLevel.write)).toBe(true);
    expect(hasPermission(snapshot, "organization.people")).toBe(false);
    expect(levelOf(snapshot, "missing")).toBe(AccessLevel.deny);
  });

  it("treats Read as less than Write", () => {
    const snapshot = { "organization.setup": AccessLevel.read };
    expect(hasPermission(snapshot, "organization.setup")).toBe(true);
    expect(hasPermission(snapshot, "organization.setup", AccessLevel.write)).toBe(false);
  });

  it("denies without a snapshot", () => {
    expect(hasPermission(null, "organization.setup")).toBe(false);
  });
});

describe("hasStaffPermission", () => {
  it("treats a plain list as Read on each code", () => {
    const snapshot = ["audit.read", "tenants.read"];
    expect(hasStaffPermission(snapshot, "audit.read")).toBe(true);
    expect(hasStaffPermission(snapshot, "audit.read", AccessLevel.write)).toBe(false);
    expect(hasStaffPermission(snapshot, "billing.manage")).toBe(false);
    expect(hasStaffPermission(undefined, "audit.read")).toBe(false);
  });
});

describe("generated catalog", () => {
  it("is generated from OpenAPI and every entry has a level", () => {
    for (const [code, entry] of Object.entries(PERMISSION_CATALOG) as [string, { level: string }][]) {
      expect(isDeclared(code)).toBe(true);
      expect(["read", "write"]).toContain(entry.level);
    }
    expect(isDeclared("organization.setup")).toBe(true);
    expect(isDeclared("not.a.code")).toBe(false);
  });
});

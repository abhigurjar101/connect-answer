import { describe, expect, it } from "vitest";

import {
  clearOnSignOut,
  clearTenant,
  createQueryClient,
  referenceKey,
  STORAGE_ALLOWLIST,
  tenantKey,
} from "./index";

describe("query keys", () => {
  it("scope data by tenant", () => {
    expect(tenantKey("t1", "people")).toEqual(["tenant", "t1", "people"]);
    expect(referenceKey("t1", "en", "states")).toEqual(["reference", "t1", "en", "states"]);
  });
});

describe("cache cleanup", () => {
  it("drops one tenant's queries on switch and everything on sign-out", () => {
    const client = createQueryClient();
    client.setQueryData(tenantKey("t1", "people"), [1]);
    client.setQueryData(referenceKey("t1", "en", "states"), ["VA"]);
    client.setQueryData(tenantKey("t2", "people"), [2]);

    clearTenant(client, "t1");
    expect(client.getQueryData(tenantKey("t1", "people"))).toBeUndefined();
    expect(client.getQueryData(referenceKey("t1", "en", "states"))).toBeUndefined();
    expect(client.getQueryData(tenantKey("t2", "people"))).toEqual([2]);

    clearOnSignOut(client);
    expect(client.getQueryCache().getAll()).toHaveLength(0);
  });

  it("does not retry client errors", () => {
    const client = createQueryClient();
    const retry = client.getDefaultOptions().queries?.retry as (n: number, e: unknown) => boolean;
    expect(retry(0, { status: 404 })).toBe(false);
    expect(retry(0, { status: 503 })).toBe(true);
    expect(retry(2, { status: 503 })).toBe(false);
  });
});

describe("storage allowlist", () => {
  it("holds presentation preferences only", () => {
    expect(STORAGE_ALLOWLIST).toEqual(["connect.theme", "connect.density"]);
  });
});

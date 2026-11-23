import { describe, expect, it } from "vitest";

import { asSentence, formatAddress, joinUrl, trimTrailingSlashes } from "./index";

describe("joinUrl", () => {
  it("joins a base and a path once", () => {
    expect(joinUrl("http://localhost:8000/", "/api/v1/tenants")).toBe(
      "http://localhost:8000/api/v1/tenants",
    );
    expect(joinUrl("http://localhost:8000", "api")).toBe("http://localhost:8000/api");
  });
});

describe("trimTrailingSlashes", () => {
  it("removes every trailing slash", () => {
    expect(trimTrailingSlashes("http://x///")).toBe("http://x");
  });
});

describe("formatAddress", () => {
  it("puts the street and the place on one line", () => {
    expect(
      formatAddress({
        line1: "1 Main St",
        line2: "Suite 2",
        city: "Richmond",
        state: "VA",
        postal_code: "23220",
      }),
    ).toBe("1 Main St, Suite 2 · Richmond, VA 23220");
  });

  it("skips empty parts", () => {
    expect(formatAddress({ line1: "", line2: "", city: "Reston", state: "", postal_code: "" })).toBe(
      "Reston",
    );
  });
});

describe("asSentence", () => {
  it("capitalises and ends with a full stop", () => {
    expect(asSentence("already registered")).toBe("Already registered.");
    expect(asSentence("Done!")).toBe("Done!");
    expect(asSentence("")).toBe("");
  });
});

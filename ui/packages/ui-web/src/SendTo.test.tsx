import { render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SendTo } from "./SendTo";

describe("SendTo", () => {
  const original = window.location;
  afterEach(() => {
    Object.defineProperty(window, "location", { configurable: true, value: original });
  });

  it("keeps the path, query and hash on the other app", () => {
    const replace = vi.fn();
    Object.defineProperty(window, "location", {
      configurable: true,
      value: { pathname: "/admin/tenants/t1", search: "?tab=users", hash: "#top", replace },
    });
    render(<SendTo origin="http://localhost:4175" />);
    expect(replace).toHaveBeenCalledWith("http://localhost:4175/admin/tenants/t1?tab=users#top");
  });
});

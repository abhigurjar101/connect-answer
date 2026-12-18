import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ImportBackdrop } from "./ImportBackdrop";

describe("ImportBackdrop", () => {
  it("keeps a moving mark behind the dashboard and out of the reading order", () => {
    const { container } = render(<ImportBackdrop />);
    const stage = container.querySelector(".imp-3d");
    expect(stage?.getAttribute("aria-hidden")).toBe("true");
    expect(container.querySelector(".imp-3d-orbit")).toBeTruthy();
    expect(container.querySelectorAll(".imp-3d-mark svg")).toHaveLength(5);
  });
});

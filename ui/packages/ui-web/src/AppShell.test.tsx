import { fireEvent, render, screen, within } from "@testing-library/react";
import { Bell, House, Users } from "lucide-react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import { AppShell } from "./AppShell";
import { Field } from "./Field";

const areas = [
  { key: "home", label: "Overview", to: "/app", icon: House },
  {
    key: "employees",
    label: "AI employees",
    to: "/app/employees",
    icon: Users,
    pages: [
      { to: "/app/employees", label: "Directory" },
      { to: "/app/sam", label: "Sam" },
    ],
  },
  { key: "alerts", label: "Notifications", to: "/app/alerts", icon: Bell, badge: <span>3</span> },
];

function renderShell(current: string, path = "/app/employees") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AppShell
        homeHref="https://connectanswer.test/"
        crumbs={[{ label: "Acme", to: "/app" }, { label: "AI employees" }]}
        account={<div className="az-user">owner@example.test</div>}
        side={{ project: <strong>Acme</strong>, label: "Workspace", areas, current, markOpenRow: true }}
        mainClassName="ws-main"
      >
        <h1>Page</h1>
      </AppShell>
    </MemoryRouter>,
  );
}

describe("AppShell", () => {
  it("renders the Azure DevOps frame: header, breadcrumb, side list and page", () => {
    const { container } = renderShell("employees");
    expect(container.querySelector(".az.ad-shell")).not.toBeNull();
    expect(screen.getByRole("link", { name: "Connect Answer home" }).getAttribute("href")).toBe(
      "https://connectanswer.test/",
    );
    const crumbs = screen.getByRole("navigation", { name: "Breadcrumb" });
    expect(within(crumbs).getByText("AI employees").getAttribute("aria-current")).toBe("page");
    expect(screen.getByRole("main").className).toBe("ad-main az-main ws-main");
    expect(screen.getByRole("heading", { name: "Page" })).toBeTruthy();
  });

  it("opens the current area, lists its pages and marks the open row", () => {
    renderShell("employees");
    const nav = screen.getByRole("navigation", { name: "Workspace" });
    expect(within(nav).getByRole("link", { name: "Sam" })).toBeTruthy();
    const open = within(nav).getByRole("link", { name: "AI employees" }).closest("li");
    expect(open?.getAttribute("data-open")).toBe("true");
    expect(within(nav).getByText("3")).toBeTruthy();
  });

  it("marks an area without pages as the current page", () => {
    renderShell("home", "/app");
    const nav = screen.getByRole("navigation", { name: "Workspace" });
    expect(within(nav).getByRole("link", { name: "Overview" }).getAttribute("aria-current")).toBe("page");
    expect(within(nav).queryByRole("link", { name: "Sam" })).toBeNull();
  });

  it("collapses the side list", () => {
    const { container } = renderShell("employees");
    fireEvent.click(screen.getByRole("button", { name: "Collapse the menu" }));
    expect(container.querySelector(".az-side")?.getAttribute("data-collapsed")).toBe("true");
    expect(screen.getByRole("button", { name: "Expand the menu" })).toBeTruthy();
  });
});

describe("Field", () => {
  it("labels the input and links hint and error", () => {
    render(<Field id="email" label="Email" hint="Work address" error="Enter an email." />);
    const input = screen.getByLabelText("Email");
    expect(input.getAttribute("aria-describedby")).toBe("email-hint email-error");
    expect(input.getAttribute("aria-invalid")).toBe("true");
    expect(screen.getByRole("alert").textContent).toBe("Enter an email.");
  });
});

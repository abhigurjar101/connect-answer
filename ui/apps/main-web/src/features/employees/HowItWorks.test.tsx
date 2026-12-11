import { cleanup, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it } from "vitest";

import { SamGuidePage, samLanes } from "../sam/GuidePage";
import { samCampaignStages, samMainStages } from "../sam/guide";
import { FlowChart } from "./HowItWorks";
import { employeeGuide } from "./guides";

afterEach(cleanup);

describe("FlowChart", () => {
  it("is an ordered list that says in words which stages stop for a person and which are optional", () => {
    render(
      <FlowChart
        label="Test flow"
        lanes={[
          {
            title: "Steps",
            stages: [
              { label: "First", who: "Reader" },
              { label: "Second", person: true },
              { label: "Third", optional: true },
            ],
          },
        ]}
      />,
    );
    const list = screen.getByRole("list", { name: "Steps" });
    expect(list.tagName).toBe("OL");
    const items = within(list).getAllByRole("listitem");
    expect(items.map((item) => item.querySelector("strong")?.textContent)).toEqual(["First", "Second", "Third"]);
    expect(within(items[0]!).getByText("Reader")).toBeTruthy();
    expect(within(items[0]!).queryByText("Can stop for a person")).toBeNull();
    expect(within(items[1]!).getByText("Can stop for a person")).toBeTruthy();
    expect(within(items[2]!).getByText("Optional")).toBeTruthy();
    expect(items[2]!.getAttribute("data-optional")).toBe("true");
    // The legend explains the marks in words.
    expect(screen.getByText("Optional stage (dashed)")).toBeTruthy();
  });

  it("labels each lane by its heading and marks a whole optional lane once", () => {
    render(<FlowChart label="Two lanes" lanes={samLanes} />);
    const campaigns = screen.getByRole("list", { name: /Campaigns/ });
    expect(within(campaigns).getAllByRole("listitem")).toHaveLength(samCampaignStages.length);
    for (const item of within(campaigns).getAllByRole("listitem")) {
      expect(item.getAttribute("data-optional")).toBe("true");
      // The lane heading says Optional; the boxes do not repeat it.
      expect(within(item).queryByText("Optional")).toBeNull();
    }
  });
});

describe("How Sam works", () => {
  it("shows the main flow and the campaigns, with the shared sections", () => {
    render(
      <MemoryRouter>
        <SamGuidePage />
      </MemoryRouter>,
    );
    expect(screen.getByRole("heading", { level: 1 }).textContent).toContain("How Sam works");
    const main = screen.getByRole("list", { name: "Every client: one list, one sequence" });
    expect(within(main).getAllByRole("listitem").map((item) => item.querySelector("strong")?.textContent)).toEqual([
      "Leads",
      "Emails",
      "Mailbox",
      "Send",
      "Replies",
      "Hot leads",
      "Reports",
    ]);
    const campaigns = screen.getByRole("list", { name: /Campaigns/ });
    expect(within(campaigns).getAllByRole("listitem").map((item) => item.querySelector("strong")?.textContent)).toEqual([
      "Tell Sam what you want",
      "Review checkpoints",
      "Launch",
      "Conversations",
    ]);
    for (const title of ["The flow", "How much Sam does alone", "What always stops for a person", "Not built yet", "The stages", "Three kinds of campaign", "The Brain"]) {
      expect(screen.getByRole("heading", { name: title })).toBeTruthy();
    }
    // Hot leads always stop for a person.
    const hot = within(main).getAllByRole("listitem")[samMainStages.findIndex((stage) => stage.label === "Hot leads")]!;
    expect(within(hot).getByText("Can stop for a person")).toBeTruthy();
    expect(screen.getByRole("link", { name: /Back to Sam/ }).getAttribute("href")).toBe("/app/sam");
  });

  it("is plain text with no em dashes or exclamation marks", () => {
    expect(JSON.stringify([samMainStages, samCampaignStages])).not.toMatch(/[—!]/);
  });
});

describe("employeeGuide", () => {
  it("points each employee with a page at its route", () => {
    expect(employeeGuide).toEqual({ outbound_sales: "/app/sam/how-it-works" });
  });
});

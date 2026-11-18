/** Page sections the AI guide can open, and how to bring one into view. */

interface SectionTarget {
  /** Page the section lives on. Omitted when it is on every page. */
  path?: string;
  target: string;
  label: string;
}

const EMPLOYEES: SectionTarget = { path: "/ai-employees", target: "ai-employees", label: "AI employees" };

const SECTIONS: Record<string, SectionTarget> = {
  employees: EMPLOYEES,
  // Older section names the guide may still send all land on the AI employees page.
  "roster-any": EMPLOYEES,
  "roster-dme": EMPLOYEES,
  "website-ai": EMPLOYEES,
  platform: { path: "/platform", target: "platform", label: "The DME platform" },
  rollout: { path: "/platform", target: "rollout", label: "How rollout works" },
  trust: { path: "/platform", target: "security", label: "Security" },
  clients: { path: "/customers", target: "customers", label: "Customers" },
  team: { path: "/company", target: "company", label: "The team" },
  contact: { target: "contact", label: "Contact" },
};

export const SHOW_SECTION_EVENT = "concierge:show-section";

export function sectionLabel(section: string): string | null {
  return SECTIONS[section]?.label ?? null;
}

function reveal(node: HTMLElement): void {
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  node.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
  node.setAttribute("data-flash", "true");
  window.setTimeout(() => node.removeAttribute("data-flash"), 1800);
}

/** Opens the page a section is on if needed, then scrolls to it and flashes it. */
export function showSection(section: string): void {
  const entry = SECTIONS[section];
  if (!entry) return;
  window.dispatchEvent(new CustomEvent(SHOW_SECTION_EVENT, { detail: section }));

  if (entry.path && window.location.pathname !== entry.path) {
    // The router listens for popstate, so this changes page without a reload.
    window.history.pushState(null, "", entry.path);
    window.dispatchEvent(new PopStateEvent("popstate"));
  }

  // The section may belong to a page that is still rendering; try for a moment.
  let tries = 0;
  const attempt = () => {
    const node = document.getElementById(entry.target);
    if (node) {
      reveal(node);
    } else if (tries++ < 30) {
      requestAnimationFrame(attempt);
    }
  };
  requestAnimationFrame(attempt);
}

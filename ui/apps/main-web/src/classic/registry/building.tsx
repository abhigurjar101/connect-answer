import { Hammer } from "lucide-react";

import type { ClassicPage } from "./types";

/** The "page being built" placeholder, in the classic style. */
export function PageBeingBuilt({ title }: { title: string }) {
  return (
    <section className="cc-card cc-building" aria-label={`${title} is being built`}>
      <Hammer size={40} strokeWidth={1.5} aria-hidden />
      <h2>{title}</h2>
      <p>This page is being rebuilt in the classic look. It will open here when it is ready.</p>
      <p>Until then, switch on &quot;New look&quot; in the header to use the same work there.</p>
    </section>
  );
}

/** A registered page that shows the placeholder until its builder replaces it. */
export function buildingPage(page: Omit<ClassicPage, "component" | "lazy">): ClassicPage {
  const Placeholder = () => <PageBeingBuilt title={page.title} />;
  Placeholder.displayName = `Building(${page.title})`;
  return { ...page, component: Placeholder };
}

import type { ComponentType } from "react";

/** A new-UI page, unchanged, inside the classic shell. Its own styles still apply; the
 *  wrapper only gives it the classic page margins and the new UI's font. */
export function mounted(Page: ComponentType): ComponentType {
  const Mounted = () => (
    <div className="cc-mounted">
      <Page />
    </div>
  );
  Mounted.displayName = `Mounted(${Page.displayName ?? Page.name ?? "Page"})`;
  return Mounted;
}

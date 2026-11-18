import type { Session } from "./session";

/** The home screen's heading and one-line summary. */
export function summarize(session: Session | null): { greeting: string; line: string } {
  if (!session) return { greeting: "Welcome", line: "" };
  const first = session.user.full_name.trim().split(/\s+/)[0] || session.user.email;
  const open = session.tenants.filter(
    (tenant) => tenant.lifecycle_status !== "suspended" && tenant.lifecycle_status !== "archived",
  ).length;
  const total = session.tenants.length;
  const line =
    total === 0
      ? "Your account isn't linked to an organization yet."
      : `${open} of ${total} organization${total === 1 ? "" : "s"} open.`;
  return { greeting: `Hello, ${first}`, line };
}

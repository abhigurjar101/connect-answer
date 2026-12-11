import { Link } from "react-router";

/** Each AI employee's "How this works" page, by employee key. An employee with no page
 *  yet has no entry here, so it shows no link rather than a dead one. */
export const employeeGuide: Record<string, string> = {
  outbound_sales: "/app/sam/how-it-works",
};

/** "Find out how this works", for one employee. Nothing when it has no page yet. The
 *  employee's name is read out after the words, so several links on one page differ. */
export function GuideLink({ who, name, className = "ws-link" }: { who: string; name: string; className?: string }) {
  const to = employeeGuide[who];
  if (!to) return null;
  return (
    <Link className={className} to={to}>
      Find out how this works<span className="visually-hidden">: {name}</span>
    </Link>
  );
}

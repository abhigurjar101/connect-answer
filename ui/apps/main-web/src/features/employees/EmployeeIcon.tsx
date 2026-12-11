/** A line icon for each AI employee, in the same style as the sidebar icons. */

const paths: Record<string, string> = {
  // A sent message, for sales outreach.
  outbound_sales: "M21 4 3 11l7 3 3 7 8-17zM10 14l5-5",
};

const fallback = "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21a8 8 0 0 1 16 0";

export function EmployeeIcon({ who, quiet }: { who: string; quiet?: boolean }) {
  return (
    <span className="ws-tile" data-quiet={quiet ? "true" : undefined} aria-hidden="true">
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
        strokeLinejoin="round"
        focusable="false"
      >
        <path d={paths[who] ?? fallback} />
      </svg>
    </span>
  );
}

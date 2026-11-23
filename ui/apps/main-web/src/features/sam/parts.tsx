import type { ReactNode } from "react";

/** A short message that stays on the page, such as a hint about what to do next. Outcomes of
 *  a click (saved, failed) go in a toast instead. */
export function Notice({ children }: { children: ReactNode }) {
  return (
    <p className="ws-notice" role="status">
      {children}
    </p>
  );
}

/** What went wrong, or nothing when there is no problem. */
export function Problem({ text }: { text: string }) {
  return text ? (
    <p className="error" role="alert">
      {text}
    </p>
  ) : null;
}

/** Shown until a tab's data arrives: "Loading...", or why it didn't load and a way to try again. */
export function Loading({ what, error, onRetry }: { what: string; error: string; onRetry: () => void }) {
  if (!error) return <p role="status">Loading...</p>;
  return (
    <div className="ad-card ad-card-pad sam-card">
      <Problem text={`${what} didn't load. ${error}`} />
      <button type="button" className="button button-secondary" onClick={onRetry}>
        Try again
      </button>
    </div>
  );
}

/** "Mar 3, 2:15 PM" */
export function when(value: string): string {
  return new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

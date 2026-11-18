import type { ReactNode } from "react";

/** A short message about something that just happened. */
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

/** "Mar 3, 2:15 PM" */
export function when(value: string): string {
  return new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

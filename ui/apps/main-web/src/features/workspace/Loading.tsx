/**
 * Shown until a page's data arrives: "Loading...", or why it didn't load and a way to try
 * again. Outcomes of a click (saved, failed) go in a toast instead.
 */
export function Loading({ what, error, onRetry }: { what: string; error: string; onRetry: () => void }) {
  if (!error) return <p role="status">Loading...</p>;
  return (
    <div className="ad-card ad-card-pad">
      <p className="error" role="alert">
        {what} didn&apos;t load. {error}
      </p>
      <button type="button" className="button button-secondary" onClick={onRetry}>
        Try again
      </button>
    </div>
  );
}

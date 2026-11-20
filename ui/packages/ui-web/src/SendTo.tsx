import { useEffect } from "react";

/**
 * Sends the browser to the same path on another app (marketing, main or admin), keeping
 * the query and hash: emailed links carry their token after `#`. Each app owns its own
 * paths, so a route that belongs to a neighbour forwards there instead of falling into
 * this app's catch-all.
 */
export function SendTo({ origin }: { origin: string }) {
  useEffect(() => {
    const { pathname, search, hash } = window.location;
    window.location.replace(`${origin}${pathname}${search}${hash}`);
  }, [origin]);
  return null;
}

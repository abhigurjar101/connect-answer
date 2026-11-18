import { reportError } from "@connect/telemetry";
import { useEffect } from "react";
import { isRouteErrorResponse, Link, useRouteError } from "react-router";

/**
 * The route error page every portal sets as `errorElement` (blueprint 12 §5). Reports the
 * error through telemetry (decision 008) without the error's data, and offers a way on.
 */
export function RouteError({ homeHref = "/" }: { homeHref?: string }) {
  const error = useRouteError();
  const notFound = isRouteErrorResponse(error) && error.status === 404;

  useEffect(() => {
    if (!notFound) reportError(error, { boundary: "route" });
  }, [error, notFound]);

  return (
    <main id="content" className="mx-auto grid max-w-3xl gap-3 px-5 py-12 font-sans text-ink">
      <h1 className="text-2xl font-semibold">
        {notFound ? "We couldn't find that page" : "Something went wrong"}
      </h1>
      <p className="text-muted">
        {notFound
          ? "The link may be old, or the page has moved."
          : "Reload the page to try again. If it keeps happening, contact sales@connectanswer.com."}
      </p>
      <p>
        <Link className="button" to={homeHref}>
          Go to the start
        </Link>
      </p>
    </main>
  );
}

/** Shown when the signed-in person lacks the permission a route needs. */
export function AccessDenied({ message }: { message?: string }) {
  return (
    <section className="ad-card ad-card-pad">
      <h1>You don&apos;t have access to this page</h1>
      <p className="ad-muted">{message ?? "Ask an administrator for access."}</p>
    </section>
  );
}

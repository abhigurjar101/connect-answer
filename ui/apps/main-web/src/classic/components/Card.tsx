import type { ReactNode } from "react";

import type { PermissionCode } from "@connect/permissions";

import { isNoAccess, noAccessText } from "../../lib/access";
import { messageOf } from "../../lib/api";

/** A white card with an optional title row, the old dashboards' panels. */
export function Card({
  title,
  icon,
  actions,
  children,
}: {
  title?: string;
  icon?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="cc-card" aria-label={title}>
      {title ? (
        <div className="cc-card-head">
          {icon}
          <span>{title}</span>
          {actions ? <span style={{ marginLeft: "auto" }}>{actions}</span> : null}
        </div>
      ) : null}
      <div className="cc-card-body">{children}</div>
    </section>
  );
}

/**
 * Loading, failed, or the content. A refusal for want of a permission
 * (`NoAccessError` from `lib/access.ts`) shows its words, which name the permission.
 */
export function LoadState({
  loading,
  error,
  onRetry,
  children,
}: {
  loading?: boolean;
  error?: unknown;
  onRetry?: () => void;
  children?: ReactNode;
}) {
  if (error) {
    return (
      <div className="cc-alert" data-tone="error" role="alert">
        {messageOf(error)}
        {onRetry && !isNoAccess(error) ? (
          <>
            {" "}
            <button type="button" className="cc-btn cc-btn-stroked" onClick={onRetry}>
              Try again
            </button>
          </>
        ) : null}
      </div>
    );
  }
  if (loading) {
    return (
      <p className="cc-loading" role="status">
        Loading...
      </p>
    );
  }
  return <>{children}</>;
}

/** A screen the person's access snapshot does not open: says which permission is missing. */
export function NoAccess({ permission, what }: { permission: PermissionCode; what: string }) {
  return (
    <div className="cc-alert" data-tone="error" role="alert">
      {noAccessText(permission, what)}
    </div>
  );
}

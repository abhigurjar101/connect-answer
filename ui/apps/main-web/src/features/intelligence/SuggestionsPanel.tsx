import { Link } from "react-router";

import { useWorkspace } from "../../app/WorkspaceContext";
import { useLoad } from "../records/hooks";
import { Section } from "../records/kit";
import { fetchSuggestions, percentText, type Status } from "./api";
import { StatusChip } from "./parts";

/**
 * Open Connect Intelligence suggestions about one area or record, for another screen to
 * show beside its own content. It renders nothing while Connect Intelligence is stopped,
 * when there is nothing to show, or when the person may not see suggestions.
 */
export function SuggestionsPanel({
  scope,
  subject,
  detector,
  status = "new",
  limit = 5,
  title = "Suggestions",
}: {
  scope?: string;
  subject?: string;
  detector?: string;
  /** Defaults to new suggestions. Pass "" for every status. */
  status?: Status | "";
  limit?: number;
  title?: string;
}) {
  const { tenant } = useWorkspace();
  const state = useLoad(() => fetchSuggestions(tenant.id, { scope, subject, detector, status, limit }), [tenant.id, scope, subject, detector, status, limit]);
  const page = state.data;
  if (!page || page.stopped_by || page.items.length === 0) return null;
  return (
    <Section
      title={title}
      description="From Connect Intelligence. Open one to see its evidence and decide."
      actions={
        page.total > page.items.length ? (
          <Link className="ad-link" to="/app/intelligence">
            All {page.total.toLocaleString()}
          </Link>
        ) : null
      }
    >
      <ul className="ws-rows" aria-label={title}>
        {page.items.map((item) => (
          <li key={item.id}>
            <div className="ws-stack">
              <Link className="ad-link" to={`/app/intelligence/${item.id}`}>
                {item.title}
              </Link>
              <span className="ws-muted">
                {percentText(item.confidence)} confidence, {item.sample_size.toLocaleString()} records
              </span>
            </div>
            <StatusChip status={item.status} label={item.status_label} />
          </li>
        ))}
      </ul>
    </Section>
  );
}

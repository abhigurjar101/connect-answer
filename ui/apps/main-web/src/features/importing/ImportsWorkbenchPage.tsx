import { useEffect, useState } from "react";
import { Link } from "react-router";

import { useWorkspace } from "../../app/WorkspaceContext";
import { fetchGroups, type Group } from "../sam/api";
import { ImportHistoryPanel } from "./ImportHistoryPanel";
import { UniversalImportWizard } from "./UniversalImportWizard";

/** Standalone workbench route (`/app/imports`) focused purely on Universal Document & Data Import. */
export function ImportsWorkbenchPage() {
  const { tenant } = useWorkspace();
  const [groups, setGroups] = useState<Group[]>([]);
  const [wizardOpen, setWizardOpen] = useState(true);
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [historyKey, setHistoryKey] = useState(0);

  useEffect(() => {
    fetchGroups(tenant.id)
      .then(setGroups)
      .catch(() => setGroups([]));
  }, [tenant.id]);

  return (
    <div style={{ display: "grid", gap: "18px" }}>
      <div
        style={{
          display: "flex",
          flexWrap: "wrap",
          alignItems: "center",
          justifyContent: "space-between",
          gap: "12px",
        }}
      >
        <p className="ws-back" style={{ margin: 0 }}>
          <Link to="/app/sam?tab=leads">&larr; Back to Sam Leads</Link>
        </p>
        <div className="rp-imp-actions">
          <Link to="/imports" className="rp-imp-btn-secondary" style={{ textDecoration: "none" }}>
            Open Clean Portal
          </Link>
          {!wizardOpen ? (
            <button
              type="button"
              className="rp-imp-btn-primary"
              onClick={() => {
                setActiveJobId(null);
                setWizardOpen(true);
              }}
            >
              New Universal Import
            </button>
          ) : null}
        </div>
      </div>

      {wizardOpen ? (
        <UniversalImportWizard
          key={activeJobId ?? "new"}
          entityType="outreach.lead"
          initialJobId={activeJobId}
          groups={groups}
          onClose={() => setWizardOpen(false)}
          onCompleted={() => setHistoryKey((k) => k + 1)}
        />
      ) : null}

      <ImportHistoryPanel
        key={historyKey}
        entityType="outreach.lead"
        onOpenJob={(jobId) => {
          setActiveJobId(jobId);
          setWizardOpen(true);
        }}
        onChanged={() => setHistoryKey((k) => k + 1)}
      />
    </div>
  );
}

import { useEffect, useState } from "react";

import { BrandLogo } from "@connect/ui-web";

import { useWorkspace } from "../../app/WorkspaceContext";
import { fetchGroups, type Group } from "../sam/api";
import { ImportBackdrop } from "./ImportBackdrop";
import { ImportHistoryPanel } from "./ImportHistoryPanel";
import { UniversalImportWizard } from "./UniversalImportWizard";
import "./importing.css";

/** Standalone workbench route (`/app/imports`) focused purely on Universal Document & Data Import. */
export function ImportsWorkbenchPage() {
  const { tenant } = useWorkspace();
  return <TenantWorkbench key={tenant.id} tenantId={tenant.id} />;
}

function TenantWorkbench({ tenantId }: { tenantId: string }) {
  const [groups, setGroups] = useState<Group[]>([]);
  const [wizardOpen, setWizardOpen] = useState(true);
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [historyKey, setHistoryKey] = useState(0);

  useEffect(() => {
    fetchGroups(tenantId)
      .then(setGroups)
      .catch(() => setGroups([]));
  }, [tenantId]);

  return (
    <div className="imp-dash imp-dash-inset">
      <ImportBackdrop />
      <div className="imp-dash-stage">
        <header className="imp-dash-bar">
          <h1 className="imp-dash-logo">
            <BrandLogo />
          </h1>
          {!wizardOpen ? (
            <button
              type="button"
              className="rp-imp-btn-primary"
              onClick={() => {
                setActiveJobId(null);
                setWizardOpen(true);
              }}
            >
              New
            </button>
          ) : null}
        </header>

        <div className="imp-dash-grid">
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
      </div>
    </div>
  );
}

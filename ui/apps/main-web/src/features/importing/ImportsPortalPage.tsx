/** [ROUTE ENTRY] Standalone `/imports` page hosting UniversalImportWizard and history. */
import { useEffect, useState } from "react";

import { ThemeProvider } from "@connect/ui-web";

import { useWorkspace, WorkspaceProvider } from "../../app/WorkspaceContext";
import { fetchGroups, type Group } from "../sam/api";
import { ImportBackdrop } from "./ImportBackdrop";
import { ImportHistoryPanel } from "./ImportHistoryPanel";
import { UniversalImportWizard } from "./UniversalImportWizard";
import "./importing.css";

function ImportsPortalContent() {
  const { tenant } = useWorkspace();
  return <TenantPortal key={tenant.id} />;
}

function TenantPortal() {
  const { tenant } = useWorkspace();
  const [groups, setGroups] = useState<Group[]>([]);
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [wizardNonce, setWizardNonce] = useState(0);
  const [historyKey, setHistoryKey] = useState(0);

  useEffect(() => {
    document.title = "Imports";
  }, []);

  useEffect(() => {
    fetchGroups(tenant.id)
      .then(setGroups)
      .catch(() => setGroups([]));
  }, [tenant.id]);

  return (
    <div className="imp-dash">
      <ImportBackdrop />
      <div className="imp-dash-stage">
        <main className="imp-dash-grid">
          <UniversalImportWizard
            key={`${activeJobId ?? "new"}-${wizardNonce}`}
            entityType="outreach.lead"
            initialJobId={activeJobId}
            groups={groups}
            onCompleted={() => setHistoryKey((k) => k + 1)}
          />

          <ImportHistoryPanel
            key={historyKey}
            entityType="outreach.lead"
            onOpenJob={(jobId) => {
              setActiveJobId(jobId);
              setWizardNonce((n) => n + 1);
            }}
            onChanged={() => setHistoryKey((k) => k + 1)}
          />
        </main>
      </div>
    </div>
  );
}

/** Distraction-free RunPayments-style standalone portal at `/imports`. */
export function ImportsPortalPage() {
  return (
    <ThemeProvider>
      <WorkspaceProvider
        fallback={
          <div className="imp-dash">
            <ImportBackdrop />
            <main className="imp-dash-stage">
              <p className="imp-dash-empty">No organization</p>
            </main>
          </div>
        }
      >
        <ImportsPortalContent />
      </WorkspaceProvider>
    </ThemeProvider>
  );
}

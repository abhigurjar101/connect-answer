import { useEffect, useState } from "react";
import { Link } from "react-router";

import { useWorkspace, WorkspaceProvider } from "../../app/WorkspaceContext";
import { fetchGroups, type Group } from "../sam/api";
import { ImportHistoryPanel } from "./ImportHistoryPanel";
import { UniversalImportWizard } from "./UniversalImportWizard";
import "./importing.css";

function ImportsPortalContent() {
  const { tenant, tenants, select } = useWorkspace();
  const [groups, setGroups] = useState<Group[]>([]);
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [wizardNonce, setWizardNonce] = useState(0);
  const [historyKey, setHistoryKey] = useState(0);

  useEffect(() => {
    document.title = "Document Imports | Connect Answer";
  }, []);

  useEffect(() => {
    fetchGroups(tenant.id)
      .then(setGroups)
      .catch(() => setGroups([]));
  }, [tenant.id]);

  return (
    <div className="rp-portal-shell">
      <header className="rp-portal-topbar">
        <div className="rp-portal-topbar-inner">
          <div className="rp-portal-brand">
            <span className="rp-portal-mark" aria-hidden="true">
              CA
            </span>
            <div>
              <h1>Connect Answer &middot; Document Imports</h1>
              <p className="rp-portal-sub">
                Multi-format intake with auto-mapping, deduplication &amp; safe rollback
              </p>
            </div>
          </div>
          <div className="rp-portal-meta">
            {tenants.length > 1 ? (
              <select
                aria-label="Organization"
                className="rp-imp-select"
                style={{ width: "auto" }}
                value={tenant.id}
                onChange={(e) => select(e.target.value)}
              >
                {tenants.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </select>
            ) : (
              <span className="rp-portal-pill">{tenant.name}</span>
            )}
            <Link to="/app/sam?tab=leads" className="rp-imp-btn-secondary" style={{ textDecoration: "none" }}>
              Sam Leads
            </Link>
            <Link to="/app" className="rp-imp-btn-secondary" style={{ textDecoration: "none" }}>
              Workspace
            </Link>
          </div>
        </div>
      </header>

      <main className="rp-portal-container">
        <div className="rp-portal-grid">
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
        </div>
      </main>
    </div>
  );
}

/** Distraction-free RunPayments-style standalone portal at `/imports`. */
export function ImportsPortalPage() {
  return (
    <WorkspaceProvider
      fallback={
        <div className="rp-portal-shell">
          <main className="rp-portal-container">
            <section className="rp-imp">
              <div className="rp-imp-card-body">
                <h2>No organization linked</h2>
                <p className="rp-imp-muted">
                  Sign in with an active workspace organization to import documents.
                </p>
              </div>
            </section>
          </main>
        </div>
      }
    >
      <ImportsPortalContent />
    </WorkspaceProvider>
  );
}

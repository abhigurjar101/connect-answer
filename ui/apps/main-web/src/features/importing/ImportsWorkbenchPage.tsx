/** [ROUTE ENTRY] Embedded `/app/imports` workbench hosting UniversalImportWizard. */
import { useEffect, useState } from "react";
import { useLocation } from "react-router";

import { BrandLogo } from "@connect/ui-web";

import { useWorkspace } from "../../app/WorkspaceContext";
import { fetchGroups, type Group } from "../sam/api";
import { ImportBackdrop } from "./ImportBackdrop";
import { UniversalImportWizard } from "./UniversalImportWizard";
import "./importing.css";

/** Standalone workbench route (`/app/imports`) focused purely on Universal Document & Data Import. */
export function ImportsWorkbenchPage() {
  const { tenant } = useWorkspace();
  return <TenantWorkbench key={tenant.id} tenantId={tenant.id} />;
}

function TenantWorkbench({ tenantId }: { tenantId: string }) {
  const { key: locationKey } = useLocation();
  const [groups, setGroups] = useState<Group[]>([]);
  const [wizardOpen, setWizardOpen] = useState(true);
  const [activeJobId, setActiveJobId] = useState<string | null>(null);

  useEffect(() => {
    setWizardOpen(true);
  }, [locationKey]);

  useEffect(() => {
    fetchGroups(tenantId)
      .then(setGroups)
      .catch(() => setGroups([]));
  }, [tenantId]);

  return (
    <div className="imp-dash imp-dash-inset">
      <ImportBackdrop />
      <div className="imp-dash-stage">
        {!wizardOpen ? (
          <header className="imp-dash-bar">
            <h1 className="imp-dash-logo">
              <BrandLogo />
            </h1>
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
          </header>
        ) : null}

        <div className="imp-dash-grid">
          {wizardOpen ? (
            <UniversalImportWizard
              key={activeJobId ?? "new"}
              entityType="outreach.lead"
              initialJobId={activeJobId}
              groups={groups}
              onClose={() => setWizardOpen(false)}
            />
          ) : null}
        </div>
      </div>
    </div>
  );
}

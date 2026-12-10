import { useQuery } from "@tanstack/react-query";
import { Navigate, useParams } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchCycle } from "../../../../features/resupply/api";
import { LoadState } from "../../../components";
import { managementPath } from "./shared";

/** `resupply/cycles/:cycleId` (the new UI's cycle link): opens the old patient management
 *  screen of that resupply order, which needs the patient's id too. */
export function CycleRedirect() {
  const { cycleId = "" } = useParams();
  const { tenant } = useWorkspace();
  const cycle = useQuery({
    queryKey: ["classic", "resupply", "cycle", tenant.id, cycleId],
    retry: false,
    queryFn: () => fetchCycle(tenant.id, cycleId),
  });
  return (
    <LoadState loading={cycle.isPending} error={cycle.error}>
      {cycle.data ? <Navigate to={managementPath(cycle.data.contact_id, cycle.data.id)} replace /> : null}
    </LoadState>
  );
}

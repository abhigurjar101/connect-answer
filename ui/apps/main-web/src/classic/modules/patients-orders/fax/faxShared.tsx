import { useQuery } from "@tanstack/react-query";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { saveFile } from "../../../../features/documents/api";
import { fetchWorkers, type Fax } from "../../../../features/intake/api";
import { apiCall } from "../../../../lib/api";
import type { Option } from "../../../components";

/** The fax's file as it is now (page edits included), named `<short id>-v<version>.<type>`. */
export interface FaxFile {
  file_name: string;
  content_type: string;
  version: number;
  data: string;
}

export const fetchFaxFile = (tenantId: string, faxId: string) => apiCall<FaxFile>(`/tenants/${tenantId}/intake/faxes/${faxId}/file`);

/** Downloads the fax's file to the person's computer. */
export const downloadFaxFile = async (tenantId: string, faxId: string) => saveFile(await fetchFaxFile(tenantId, faxId));

/** The Incoming Fax screens' shared bits: the old labels and the people a fax can go to. */

export const FAX_PATH = "/classic/dashboard/user/incomingFax";

/** The old screen's words: a fax is a "Document" there. */
export const LABEL = {
  FAX_ID: "Document Id",
  FAX_FROM: "Document From",
  NEW_FAX: "New",
  FAX_ERRORS: "Exception",
  PROCESSED_FAX: "Processed",
  DELETED_FAX: "Deleted",
  FAX_ASSIGNMENT: "Document Assignment",
  AUDIT_ASSIGNMENT: "Audit Assignment",
  VIEW_FAX: "View Document",
  PROCESS_FAX: "Process Document",
  NO_OF_FAX_ASSIGNED: "No. of Document Assigned",
  FAX_PROCESSED: "Document Processed",
};

/** The old tabs and the inbox status each lists. */
export const FAX_TABS = [
  { id: "newFax", label: LABEL.NEW_FAX, status: "new" },
  { id: "faxError", label: LABEL.FAX_ERRORS, status: "exception" },
  { id: "processedFax", label: LABEL.PROCESSED_FAX, status: "processed" },
  { id: "deletedFax", label: LABEL.DELETED_FAX, status: "rejected" },
] as const;

export const SOURCE_LABEL: Record<string, string> = { email: "Email", upload: "Added by hand" };

/** "FX-1A2B3C4D": a short, stable id for the grid from the fax's id. */
export const faxNumber = (fax: Pick<Fax, "id">) => fax.id.replace(/-/g, "").slice(0, 8).toUpperCase();

/** The members a fax can be assigned to (people allowed to work intake). */
export function useWorkers() {
  const { tenant } = useWorkspace();
  const workers = useQuery({
    queryKey: ["classic", "po", "fax-workers", tenant.id],
    staleTime: 5 * 60_000,
    retry: false,
    queryFn: async () => {
      try {
        return await fetchWorkers(tenant.id);
      } catch {
        return { workers: [], can_assign_others: false };
      }
    },
  });
  const list = workers.data?.workers ?? [];
  const options: Option[] = list.map((worker) => ({ value: worker.user_id, label: worker.name }));
  const nameOf = (id: string | null | undefined) => (id ? (list.find((worker) => worker.user_id === id)?.name ?? "") : "");
  return { list, options, nameOf, canAssignOthers: workers.data?.can_assign_others ?? false };
}

/** A page image (base64 PNG) as an `<img>` source. */
export const pngSource = (image: string) => (image.startsWith("data:") ? image : `data:image/png;base64,${image}`);

import { useState } from "react";

import { Dialog, SelectField } from "../../components";

/** The old "Bulk Action" dialog: one status for every chosen product. The old statuses
 *  Discontinued and Obsolete both mean "not in use" in the new API. */
const STATUSES = [
  { value: "Active", label: "Active" },
  { value: "Discontinued", label: "Discontinued" },
  { value: "Obsolete", label: "Obsolete" },
];

export function BulkActionDialog({ count, onApply, onClose }: { count: number; onApply: (active: boolean) => void; onClose: () => void }) {
  const [status, setStatus] = useState("");
  return (
    <Dialog
      title="Bulk Action"
      onClose={onClose}
      width={420}
      actions={
        <>
          <button type="button" className="cc-btn inv-green" disabled={!status} onClick={() => onApply(status === "Active")}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <p className="inv-note">
        {count} product{count === 1 ? "" : "s"} chosen.
      </p>
      <SelectField label="Status" required placeholder="Select" options={STATUSES} value={status} onChange={(event) => setStatus(event.target.value)} />
    </Dialog>
  );
}

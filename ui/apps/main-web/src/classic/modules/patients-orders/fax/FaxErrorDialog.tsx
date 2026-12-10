import { TriangleAlert } from "lucide-react";

import type { Fax } from "../../../../features/intake/api";
import { Dialog } from "../../../components";
import "./fax.css";
import { faxNumber } from "./faxShared";

/** The old "Notification Error" list: what went wrong with a fax in the Exception tab. */
export function FaxErrorList({ fax }: { fax: Fax }) {
  const errors = [fax.problem, ...fax.cases.filter((card) => card.state === "needs_person" && card.reason_label).map((card) => `${card.number}: ${card.reason_label}`)].filter(Boolean);
  if (errors.length === 0) return <p className="cc-loading">No errors recorded for this document.</p>;
  return (
    <ul className="po-fax-errors" aria-label="Errors">
      {errors.map((error) => (
        <li key={error} className="cc-alert" data-tone="error">
          <TriangleAlert size={14} aria-hidden /> <strong>Document {faxNumber(fax)}</strong>
          <div>{error}</div>
        </li>
      ))}
    </ul>
  );
}

export function FaxErrorDialog({ fax, onClose }: { fax: Fax; onClose: () => void }) {
  return (
    <Dialog
      title="Notification Error"
      onClose={onClose}
      actions={
        <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
          Close
        </button>
      }
    >
      <FaxErrorList fax={fax} />
    </Dialog>
  );
}

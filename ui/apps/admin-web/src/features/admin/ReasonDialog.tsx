import { useEffect, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";

interface ReasonDialogProps {
  /** null keeps the dialog closed. */
  title: string | null;
  /** Who will read the reason and what the action does. */
  note: string;
  confirmLabel: string;
  busy: boolean;
  error: string;
  onConfirm: (reason: string) => void;
  onCancel: () => void;
  /** Extra fields for the action, shown above the reason. */
  children?: ReactNode;
}

/**
 * Asks for the reason every staff action needs. A native modal dialog, so focus stays
 * inside it and Escape closes it.
 */
export function ReasonDialog({
  title,
  note,
  confirmLabel,
  busy,
  error,
  onConfirm,
  onCancel,
  children,
}: ReasonDialogProps) {
  const ref = useRef<HTMLDialogElement>(null);
  const [reason, setReason] = useState("");
  const [problem, setProblem] = useState("");

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (title && !dialog.open) {
      setReason("");
      setProblem("");
      dialog.showModal();
    }
    if (!title && dialog.open) dialog.close();
  }, [title]);

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (reason.trim().length < 5) {
      setProblem("Give a reason of at least a few words.");
      return;
    }
    onConfirm(reason.trim());
  };

  return (
    <dialog ref={ref} className="ad-dialog" aria-labelledby="reason-title" onCancel={onCancel}>
      <form onSubmit={submit} noValidate>
        <h2 id="reason-title">{title}</h2>
        <p className="ad-muted">{note}</p>
        {children}
        <label htmlFor="reason-text">Reason</label>
        <textarea
          id="reason-text"
          rows={4}
          maxLength={500}
          value={reason}
          aria-invalid={problem ? true : undefined}
          aria-describedby={problem || error ? "reason-problem" : undefined}
          onChange={(event) => {
            setReason(event.target.value);
            setProblem("");
          }}
        />
        {problem || error ? (
          <p className="ad-error" id="reason-problem" role="alert">
            {problem || error}
          </p>
        ) : null}
        <div className="ad-dialog-actions">
          <button type="button" className="ad-button ad-button-quiet" onClick={onCancel}>
            Cancel
          </button>
          <button type="submit" className="ad-button" disabled={busy}>
            {busy ? "Working..." : confirmLabel}
          </button>
        </div>
      </form>
    </dialog>
  );
}

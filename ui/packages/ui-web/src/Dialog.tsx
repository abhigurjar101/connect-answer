import { Dialog as Base } from "@base-ui/react/dialog";
import { X } from "lucide-react";
import { useState, type ReactNode } from "react";

import { Button } from "./Button";
import { cn } from "./cn";
import { fadeIn, popIn, Presence } from "./motion";

export interface DialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description?: ReactNode;
  children?: ReactNode;
  /** Actions row at the bottom (Save, Cancel). */
  footer?: ReactNode;
  size?: "sm" | "md" | "lg";
}

/** A modal dialog. Focus is trapped, Escape closes, focus returns to the opener (Base UI). */
export function Dialog({ open, onOpenChange, title, description, children, footer, size = "md" }: DialogProps) {
  return (
    <Base.Root open={open} onOpenChange={(next) => onOpenChange(next)}>
      <Presence open={open}>
        <Base.Portal keepMounted>
          <Base.Backdrop className="kit-backdrop" render={fadeIn} />
          <Base.Popup className={cn("kit-dialog", `kit-dialog-${size}`)} render={popIn}>
            <header className="kit-dialog-head">
              <Base.Title className="kit-dialog-title">{title}</Base.Title>
              <Base.Close className="kit-icon-button" aria-label="Close">
                <X size={16} aria-hidden />
              </Base.Close>
            </header>
            {description ? <Base.Description className="kit-dialog-text">{description}</Base.Description> : null}
            {children ? <div className="kit-dialog-body">{children}</div> : null}
            {footer ? <footer className="kit-dialog-foot">{footer}</footer> : null}
          </Base.Popup>
        </Base.Portal>
      </Presence>
    </Base.Root>
  );
}

export interface ConfirmDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  message: ReactNode;
  confirmLabel: string;
  cancelLabel?: string;
  /** "danger" for deletes and other actions that cannot be undone. */
  tone?: "primary" | "danger";
  /** May return a promise: the button shows as busy until it settles, then the dialog closes. */
  onConfirm: () => void | Promise<void>;
}

/** Asks before an action. Closes only after `onConfirm` succeeds; a failure keeps it open. */
export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  message,
  confirmLabel,
  cancelLabel = "Cancel",
  tone = "primary",
  onConfirm,
}: ConfirmDialogProps) {
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState(false);
  const confirm = async () => {
    setPending(true);
    setFailed(false);
    try {
      await onConfirm();
      onOpenChange(false);
    } catch {
      // Stays open so the person can try again; the action reports details itself if it can.
      setFailed(true);
    } finally {
      setPending(false);
    }
  };
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (pending) return;
        if (!next) setFailed(false);
        onOpenChange(next);
      }}
      title={title}
      description={message}
      size="sm"
      footer={
        <>
          <Button
            tone="secondary"
            onClick={() => {
              setFailed(false);
              onOpenChange(false);
            }}
            disabled={pending}
          >
            {cancelLabel}
          </Button>
          <Button tone={tone} pending={pending} onClick={() => void confirm()}>
            {confirmLabel}
          </Button>
        </>
      }
    >
      {failed ? (
        <p className="ws-hint error" role="alert">
          That did not work. Try again.
        </p>
      ) : null}
    </Dialog>
  );
}

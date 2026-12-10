import { X } from "lucide-react";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useRef,
  useState,
  type ReactNode,
} from "react";

/**
 * Classic dialogs: a blue title bar with a close button, the content, and the buttons at
 * the bottom right. Escape and the close button call `onClose`. Focus moves into the
 * dialog when it opens and back where it was when it closes.
 */
export function Dialog({
  title,
  children,
  actions,
  onClose,
  width,
}: {
  title: string;
  children: ReactNode;
  /** Buttons at the bottom (use `.cc-btn`). */
  actions?: ReactNode;
  onClose: () => void;
  width?: number;
}) {
  const id = useId();
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    box.current?.focus();
    return () => before?.focus?.();
  }, []);

  return (
    <div className="cc-dialog-backdrop" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
      <div
        ref={box}
        className="cc-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={id}
        tabIndex={-1}
        style={width ? { width: `min(${width}px, calc(100vw - 32px))` } : undefined}
        onKeyDown={(event) => {
          if (event.key === "Escape") {
            event.stopPropagation();
            onClose();
          }
        }}
      >
        <div className="cc-dialog-head">
          <h2 id={id}>{title}</h2>
          <button type="button" className="cc-icon-button" aria-label="Close" onClick={onClose}>
            <X size={18} aria-hidden />
          </button>
        </div>
        <div className="cc-dialog-body">{children}</div>
        {actions ? <div className="cc-dialog-actions">{actions}</div> : null}
      </div>
    </div>
  );
}

export interface ConfirmOptions {
  title?: string;
  message: ReactNode;
  confirmLabel?: string;
  cancelLabel?: string;
  /** A red confirm button, for deleting or voiding. */
  danger?: boolean;
}

/** A yes/no question. Prefer `useConfirm()`. */
export function ConfirmDialog({
  title = "Confirmation",
  message,
  confirmLabel = "Yes",
  cancelLabel = "No",
  danger,
  onAnswer,
}: ConfirmOptions & { onAnswer: (yes: boolean) => void }) {
  return (
    <Dialog
      title={title}
      onClose={() => onAnswer(false)}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => onAnswer(false)}>
            {cancelLabel}
          </button>
          <button
            type="button"
            className={danger ? "cc-btn cc-btn-warn" : "cc-btn"}
            onClick={() => onAnswer(true)}
          >
            {confirmLabel}
          </button>
        </>
      }
    >
      {typeof message === "string" ? <p style={{ margin: 0 }}>{message}</p> : message}
    </Dialog>
  );
}

type Ask = (options: ConfirmOptions) => Promise<boolean>;

const ConfirmContext = createContext<Ask | null>(null);

/** Gives `useConfirm()` to everything below it. The classic shell has one. */
export function ConfirmProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState<(ConfirmOptions & { resolve: (yes: boolean) => void }) | null>(null);
  const ask = useCallback<Ask>(
    (options) => new Promise<boolean>((resolve) => setOpen({ ...options, resolve })),
    [],
  );
  return (
    <ConfirmContext.Provider value={ask}>
      {children}
      {open ? (
        <ConfirmDialog
          {...open}
          onAnswer={(yes) => {
            open.resolve(yes);
            setOpen(null);
          }}
        />
      ) : null}
    </ConfirmContext.Provider>
  );
}

/** `if (await confirm({ message: "Void this claim?", danger: true })) ...` */
export function useConfirm(): Ask {
  const ask = useContext(ConfirmContext);
  if (!ask) throw new Error("useConfirm must be used within ConfirmProvider");
  return ask;
}

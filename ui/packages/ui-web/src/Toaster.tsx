import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";

/**
 * Short notices after an action, in the Azure DevOps manner: a dark bar at the bottom of the
 * screen. A success goes away by itself; a failure stays until it is dismissed and can offer
 * "Try again". Successes are announced politely, failures as alerts.
 */
export type ToastTone = "success" | "error";

export interface ToastAction {
  label: string;
  run: () => void;
}

export interface Toast {
  id: number;
  tone: ToastTone;
  text: string;
  action?: ToastAction;
}

export interface Toaster {
  success: (text: string) => void;
  error: (text: string, action?: ToastAction) => void;
  dismiss: (id: number) => void;
}

const SUCCESS_MS = 5000;
const MAX_SHOWN = 3;

const ToastContext = createContext<Toaster | null>(null);

/** Shows toasts for everything below it. One per app, near the root. */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const next = useRef(1);
  const timers = useRef(new Map<number, ReturnType<typeof setTimeout>>());

  const dismiss = useCallback((id: number) => {
    const timer = timers.current.get(id);
    if (timer) clearTimeout(timer);
    timers.current.delete(id);
    setToasts((list) => list.filter((item) => item.id !== id));
  }, []);

  const show = useCallback(
    (tone: ToastTone, text: string, action?: ToastAction) => {
      const id = next.current++;
      setToasts((list) => [...list, { id, tone, text, action }].slice(-MAX_SHOWN));
      if (tone === "success") {
        timers.current.set(
          id,
          setTimeout(() => dismiss(id), SUCCESS_MS),
        );
      }
    },
    [dismiss],
  );

  useEffect(() => {
    const pending = timers.current;
    return () => {
      for (const timer of pending.values()) clearTimeout(timer);
      pending.clear();
    };
  }, []);

  const value = useMemo<Toaster>(
    () => ({
      success: (text) => show("success", text),
      error: (text, action) => show("error", text, action),
      dismiss,
    }),
    [show, dismiss],
  );

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div className="toasts" aria-label="Notifications">
        <div role="status" aria-live="polite" className="toasts-list">
          {toasts
            .filter((item) => item.tone === "success")
            .map((item) => (
              <ToastBar key={item.id} toast={item} onDismiss={dismiss} />
            ))}
        </div>
        <div role="alert" aria-live="assertive" className="toasts-list">
          {toasts
            .filter((item) => item.tone === "error")
            .map((item) => (
              <ToastBar key={item.id} toast={item} onDismiss={dismiss} />
            ))}
        </div>
      </div>
    </ToastContext.Provider>
  );
}

function ToastBar({ toast, onDismiss }: { toast: Toast; onDismiss: (id: number) => void }) {
  return (
    <div className="toast" data-tone={toast.tone}>
      <span className="toast-icon" aria-hidden="true">
        {toast.tone === "success" ? (
          <svg viewBox="0 0 16 16" width="16" height="16">
            <circle cx="8" cy="8" r="8" fill="currentColor" />
            <path d="M4.5 8.2 7 10.6l4.6-5" fill="none" stroke="#fff" strokeWidth="1.6" />
          </svg>
        ) : (
          <svg viewBox="0 0 16 16" width="16" height="16">
            <circle cx="8" cy="8" r="8" fill="currentColor" />
            <path d="M8 4v5M8 11v1.4" fill="none" stroke="#fff" strokeWidth="1.8" />
          </svg>
        )}
      </span>
      <span className="toast-text">{toast.text}</span>
      {toast.action ? (
        <button
          type="button"
          className="toast-action"
          onClick={() => {
            onDismiss(toast.id);
            toast.action?.run();
          }}
        >
          {toast.action.label}
        </button>
      ) : null}
      <button type="button" className="toast-close" aria-label="Dismiss" onClick={() => onDismiss(toast.id)}>
        <svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true">
          <path d="M3 3l10 10M13 3 3 13" stroke="currentColor" strokeWidth="1.6" />
        </svg>
      </button>
    </div>
  );
}

/** The app's toaster. Outside a ToastProvider it does nothing, so a page still works. */
export function useToast(): Toaster {
  return useContext(ToastContext) ?? silent;
}

const silent: Toaster = { success: () => undefined, error: () => undefined, dismiss: () => undefined };

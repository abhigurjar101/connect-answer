import { createContext, useContext, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { Toaster as Sonner, toast as sonner } from "sonner";
// Sonner also injects these as a <style> tag, which our CSP (style-src 'self') blocks; the
// bundled file is served from our own origin, so the toasts keep their styles in production.
import "sonner/dist/styles.css";

/**
 * Short notices after an action, shown by Sonner. Every toast goes away by itself; a failure
 * stays longer, and longer again when it offers "Try again". Pointing at the toasts holds them.
 * The same notice twice replaces the first instead of stacking. Successes are announced
 * politely, failures as alerts (the roles sit on the text inside each toast).
 */
export type ToastTone = "success" | "error";

export interface ToastAction {
  label: string;
  run: () => void;
}

export interface Toast {
  id: string;
  tone: ToastTone;
  text: string;
  action?: ToastAction;
}

export interface Toaster {
  success: (text: string) => void;
  error: (text: string, action?: ToastAction) => void;
  dismiss: (id: string) => void;
}

export const SUCCESS_MS = 5000;
export const ERROR_MS = 8000;
export const ACTION_MS = 12000;
const MAX_SHOWN = 3;

const ToastContext = createContext<Toaster | null>(null);

/** Follows the page theme (`data-theme` on <html>), which Sonner cannot see by itself. */
function usePageTheme(): "light" | "dark" {
  const read = (): "light" | "dark" => (document.documentElement.dataset.theme === "dark" ? "dark" : "light");
  const [theme, setTheme] = useState(read);
  useEffect(() => {
    const observer = new MutationObserver(() => setTheme(read()));
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => observer.disconnect();
  }, []);
  return theme;
}

/** Shows toasts for everything below it. One per app, near the root. */
export function ToastProvider({ children }: { children: ReactNode }) {
  const theme = usePageTheme();
  // Sonner keeps one list for the page and replays it to the next Toaster: clear it when this
  // provider goes (sign-out, a new app tree), so old notices do not come back.
  useEffect(() => () => void sonner.dismiss(), []);

  const value = useMemo<Toaster>(
    () => ({
      // The id is the notice itself, so the same notice again replaces the one on screen.
      success: (text) => void sonner.success(<span role="status">{text}</span>, { id: `success:${text}`, duration: SUCCESS_MS }),
      error: (text, action) => {
        sonner.error(<span role="alert">{text}</span>, {
          id: `error:${text}`,
          duration: action ? ACTION_MS : ERROR_MS,
          action: action ? { label: action.label, onClick: () => action.run() } : undefined,
        });
      },
      dismiss: (id) => void sonner.dismiss(id),
    }),
    [],
  );

  return (
    <ToastContext.Provider value={value}>
      {children}
      <Sonner
        theme={theme}
        position="bottom-center"
        visibleToasts={MAX_SHOWN}
        closeButton
        richColors
        containerAriaLabel="Notifications"
      />
    </ToastContext.Provider>
  );
}

/** The app's toaster. Outside a ToastProvider it does nothing, so a page still works. */
export function useToast(): Toaster {
  return useContext(ToastContext) ?? silent;
}

const silent: Toaster = { success: () => undefined, error: () => undefined, dismiss: () => undefined };

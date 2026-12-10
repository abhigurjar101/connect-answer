import { CircleAlert, CircleCheck, Info, TriangleAlert, X } from "lucide-react";
import { createContext, useCallback, useContext, useMemo, useRef, useState, type ReactNode } from "react";

/**
 * Classic notices: coloured boxes at the top right (green success, red error, amber
 * warning, blue information), as the old app showed them. Each closes by itself or with
 * its close button. Errors are announced as alerts, the rest politely.
 */
export type ClassicToastTone = "success" | "error" | "warning" | "info";

interface ToastItem {
  id: number;
  tone: ClassicToastTone;
  text: string;
}

export interface ClassicToaster {
  success: (text: string) => void;
  error: (text: string) => void;
  warning: (text: string) => void;
  info: (text: string) => void;
}

const LIFETIME: Record<ClassicToastTone, number> = { success: 4000, info: 5000, warning: 7000, error: 8000 };
const ICON = { success: CircleCheck, error: CircleAlert, warning: TriangleAlert, info: Info };

const ToastContext = createContext<ClassicToaster | null>(null);

export function ClassicToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const next = useRef(1);

  const close = useCallback((id: number) => setItems((list) => list.filter((item) => item.id !== id)), []);
  const show = useCallback(
    (tone: ClassicToastTone, text: string) => {
      const id = next.current++;
      setItems((list) => [...list.filter((item) => item.text !== text), { id, tone, text }].slice(-4));
      setTimeout(() => close(id), LIFETIME[tone]);
    },
    [close],
  );
  const api = useMemo<ClassicToaster>(
    () => ({
      success: (text) => show("success", text),
      error: (text) => show("error", text),
      warning: (text) => show("warning", text),
      info: (text) => show("info", text),
    }),
    [show],
  );

  return (
    <ToastContext.Provider value={api}>
      {children}
      <div className="cc-toasts">
        {items.map((item) => {
          const Icon = ICON[item.tone];
          return (
            <div
              key={item.id}
              className="cc-toast"
              data-tone={item.tone}
              role={item.tone === "error" ? "alert" : "status"}
            >
              <Icon size={18} aria-hidden />
              <p>{item.text}</p>
              <button type="button" aria-label="Close" onClick={() => close(item.id)}>
                <X size={16} aria-hidden />
              </button>
            </div>
          );
        })}
      </div>
    </ToastContext.Provider>
  );
}

export function useClassicToast(): ClassicToaster {
  const value = useContext(ToastContext);
  if (!value) throw new Error("useClassicToast must be used within ClassicToastProvider");
  return value;
}

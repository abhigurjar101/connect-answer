import { readPreference, writePreference } from "@connect/cache-policy";
import { createContext, createElement, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

export type ThemePreference = "light" | "dark" | "system";
export type Theme = "light" | "dark";

const KEY = "connect.theme";
const DARK_QUERY = "(prefers-color-scheme: dark)";

function stored(): ThemePreference {
  const value = readPreference(KEY);
  // The computer's setting until a person chooses.
  return value === "light" || value === "dark" ? value : "system";
}

function resolve(preference: ThemePreference): Theme {
  if (preference !== "system") return preference;
  return globalThis.matchMedia?.(DARK_QUERY).matches ? "dark" : "light";
}

/** Sets `data-theme` on <html>; the dark tokens apply under `[data-theme="dark"]`. */
export function applyTheme(preference: ThemePreference = stored()): Theme {
  const theme = resolve(preference);
  document.documentElement.dataset.theme = theme;
  return theme;
}

export interface ThemeState {
  preference: ThemePreference;
  theme: Theme;
  setPreference: (next: ThemePreference) => void;
}

/** Exported for stories and tests that must not change the page theme; apps use ThemeProvider. */
export const ThemeContext = createContext<ThemeState | null>(null);

/**
 * Owns the page theme for the screens inside it (the `/app` shell). The theme lives while the
 * provider is mounted: leaving it (to `/classic` or sign-in) returns the page to light.
 */
export function ThemeProvider({ children }: { children: ReactNode }) {
  const [preference, setPreferenceState] = useState<ThemePreference>(stored);
  const [theme, setTheme] = useState<Theme>(() => resolve(preference));

  useEffect(() => {
    setTheme(applyTheme(preference));
    if (preference !== "system") return;
    const media = globalThis.matchMedia?.(DARK_QUERY);
    const follow = () => setTheme(applyTheme("system"));
    media?.addEventListener("change", follow);
    return () => media?.removeEventListener("change", follow);
  }, [preference]);

  useEffect(() => () => void delete document.documentElement.dataset.theme, []);

  const setPreference = useCallback((next: ThemePreference) => {
    writePreference(KEY, next);
    setPreferenceState(next);
  }, []);

  const value = useMemo(() => ({ preference, theme, setPreference }), [preference, theme, setPreference]);
  return createElement(ThemeContext.Provider, { value }, children);
}

/** The person's theme choice (a presentation preference on the storage allowlist). */
export function useTheme(): ThemeState {
  const state = useContext(ThemeContext);
  if (!state) throw new Error("useTheme() needs a <ThemeProvider> above it");
  return state;
}

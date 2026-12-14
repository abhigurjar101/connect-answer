import { readPreference, writePreference } from "@connect/cache-policy";
import { useCallback, useEffect, useState } from "react";

export type ThemePreference = "light" | "dark" | "system";
export type Theme = "light" | "dark";

const KEY = "connect.theme";
const DARK_QUERY = "(prefers-color-scheme: dark)";

function stored(): ThemePreference {
  const value = readPreference(KEY);
  // Light until a person chooses: screens are opted into dark one by one.
  return value === "dark" || value === "system" ? value : "light";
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

/** The person's theme choice (a presentation preference on the storage allowlist). */
export function useTheme() {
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

  // Until every screen is checked in dark, the theme lives only while this hook is mounted;
  // leaving the page returns to light. shortcut: move to the app shell once screens are checked.
  useEffect(() => () => void delete document.documentElement.dataset.theme, []);

  const setPreference = useCallback((next: ThemePreference) => {
    writePreference(KEY, next);
    setPreferenceState(next);
  }, []);

  return { preference, theme, setPreference };
}

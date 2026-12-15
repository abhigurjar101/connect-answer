import { Monitor, Moon, Sun } from "lucide-react";

import { useTheme, type ThemePreference } from "./theme";

const NEXT: Record<ThemePreference, ThemePreference> = { system: "light", light: "dark", dark: "system" };
const LABEL: Record<ThemePreference, string> = { system: "Follow the system", light: "Light", dark: "Dark" };
const ICON = { system: Monitor, light: Sun, dark: Moon };

/** The header's theme button: each press moves system → light → dark → system. */
export function ThemeToggle() {
  const { preference, setPreference } = useTheme();
  const Icon = ICON[preference];
  const label = `Theme: ${LABEL[preference]}. Change to ${LABEL[NEXT[preference]].toLowerCase()}`;
  return (
    <button type="button" className="kit-theme-toggle" onClick={() => setPreference(NEXT[preference])} aria-label={label} title={label}>
      <Icon size={18} aria-hidden />
    </button>
  );
}

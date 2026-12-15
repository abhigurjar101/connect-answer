import type { Meta, StoryObj } from "@storybook/react-vite";
import { useState } from "react";

import { ThemeContext, type ThemePreference } from "./theme";
import { ThemeToggle } from "./ThemeToggle";

// The toggle gets its state from context here, so pressing it leaves the page theme to the
// Storybook toolbar (the app's ThemeProvider would change <html> itself).
function Toggle({ start }: { start: ThemePreference }) {
  const [preference, setPreference] = useState<ThemePreference>(start);
  return (
    <ThemeContext.Provider value={{ preference, theme: preference === "dark" ? "dark" : "light", setPreference }}>
      <div className="az">
        <div className="az-user">
          <ThemeToggle />
          <span>{preference}</span>
        </div>
      </div>
    </ThemeContext.Provider>
  );
}

const meta = { title: "Kit/ThemeToggle", component: Toggle } satisfies Meta<typeof Toggle>;
export default meta;

export const FollowingTheSystem: StoryObj<typeof meta> = { args: { start: "system" } };
export const Dark: StoryObj<typeof meta> = { args: { start: "dark" } };

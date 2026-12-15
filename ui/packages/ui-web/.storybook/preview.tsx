import "../src/styles/index.css";
import "../src/styles/shell.css";

import { withThemeByDataAttribute } from "@storybook/addon-themes";
import type { Preview } from "@storybook/react-vite";
import { MemoryRouter } from "react-router";

import { ToastProvider } from "../src/Toaster";

const preview: Preview = {
  decorators: [
    // Stories sit in the workspace frame, the way screens use the kit. `bare` skips it (AppShell).
    (Story, { parameters }) => (
      <MemoryRouter>
        <ToastProvider>
          {parameters.bare ? (
            <Story />
          ) : (
            <div className="az" style={{ minHeight: "100vh", background: "var(--color-paper-deep)" }}>
              <main className="ws-main" style={{ padding: 24 }}>
                <Story />
              </main>
            </div>
          )}
        </ToastProvider>
      </MemoryRouter>
    ),
    // Light and dark from the toolbar: the same `data-theme` on <html> the apps use.
    withThemeByDataAttribute({
      themes: { light: "light", dark: "dark" },
      defaultTheme: "light",
      attributeName: "data-theme",
      parentSelector: "html",
    }),
  ],
  parameters: {
    layout: "fullscreen",
    a11y: { test: "error" },
  },
};

export default preview;

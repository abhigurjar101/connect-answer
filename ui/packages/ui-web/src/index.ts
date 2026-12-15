/**
 * Source-owned components for the web portals (blueprint 11 §2, decisions 007 and 010).
 * Features import components from here, never from a third-party kit. When a headless
 * primitive is needed, Base UI is used inside these facades only.
 *
 * Styles:
 *   @connect/ui-web/styles.css  tokens, controls and base rules (every web app)
 *   @connect/ui-web/shell.css   the Azure DevOps app shell and kit (main-web, admin-web)
 *   @connect/ui-web/site.css    the public site base (marketing-web, main-web sign-in)
 */
export { AppShell, Breadcrumbs } from "./AppShell";
export type { AppShellProps, Crumb, ShellArea, ShellPage } from "./AppShell";
export { ArrowIcon, BrandLogo, logoOnDark, logoOnLight } from "./brand/BrandLogo";
export { Button } from "./Button";
export { Field } from "./Field";
export type { FieldProps } from "./Field";
export { AccessDenied, RouteError } from "./RouteError";
export { SendTo } from "./SendTo";
export { TextField } from "./TextField";
export { ToastProvider, useToast } from "./Toaster";
export type { Toast, ToastAction, Toaster, ToastTone } from "./Toaster";

// The kit: facades over Base UI (decision 010). Features never import Base UI directly.
export { cn } from "./cn";
export { applyTheme, ThemeProvider, useTheme } from "./theme";
export { ThemeToggle } from "./ThemeToggle";
export type { Theme, ThemePreference } from "./theme";
export { ConfirmDialog, Dialog } from "./Dialog";
export type { ConfirmDialogProps, DialogProps } from "./Dialog";
export { Menu, Popover, Tooltip } from "./Overlays";
export type { MenuItem } from "./Overlays";
export { Checkbox, ComboboxField, SelectField, Switch } from "./FormControls";
export type { ComboboxFieldProps, Option, SelectFieldProps } from "./FormControls";
export { Accordion, EmptyState, PageHeader, Skeleton, Tabs } from "./Layout";
export type { AccordionItem, TabItem } from "./Layout";
export { CommandPalette, useCommandPaletteShortcut } from "./CommandPalette";
export type { Command } from "./CommandPalette";
export { SplitPane } from "./SplitPane";
// PdfViewer is not re-exported here: import it from "@connect/ui-web/pdf" so PDF.js stays
// out of every page that does not show a document.

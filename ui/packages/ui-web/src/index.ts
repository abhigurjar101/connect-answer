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

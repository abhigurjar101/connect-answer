import type { FeatureManifest } from "@connect/route-manifest";

/** Public account pages: sign-in, registration, email links. No session needed. */
export const authRoutes: FeatureManifest = {
  feature: "auth",
  routes: [
    {
      path: "/login",
      lazy: () => import("./LoginPage").then((m) => ({ Component: m.LoginPage })),
    },
    {
      path: "/register",
      lazy: () => import("./RegisterPage").then((m) => ({ Component: m.RegisterPage })),
    },
    {
      path: "/verify-email",
      lazy: () => import("./VerifyEmailPage").then((m) => ({ Component: m.VerifyEmailPage })),
    },
    {
      path: "/forgot-password",
      lazy: () => import("./ForgotPasswordPage").then((m) => ({ Component: m.ForgotPasswordPage })),
    },
    {
      path: "/reset-password",
      lazy: () => import("./ResetPasswordPage").then((m) => ({ Component: m.ResetPasswordPage })),
    },
    {
      path: "/accept-invite",
      lazy: () => import("./AcceptInvitePage").then((m) => ({ Component: m.AcceptInvitePage })),
    },
  ],
};

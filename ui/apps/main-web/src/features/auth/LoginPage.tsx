import { applyFieldErrors, signInSchema, useZodForm } from "@connect/forms";
import { safeReturnPath } from "@connect/route-manifest";
import { ArrowIcon } from "@connect/ui-web";
import { useEffect, useState } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router";

import { useSession } from "../../app/session";
import { env } from "../../lib/env";
import { AuthField, PasswordField } from "./AuthField";
import { AuthLayout } from "./AuthLayout";
import { BffLoginPage } from "./BffLoginPage";
import { CheckEmail } from "./CheckEmail";
import { ApiError, messageOf, signIn, staffSignInOffered } from "./api";

/** What another page passes when it sends the person here. */
export interface LoginLocationState {
  from?: string;
  notice?: string;
}

/** Only ever return to a path inside the client workspace (path, query and hash kept). */
function returnPath(from: string | undefined): string {
  return safeReturnPath(from, { allowedPrefixes: ["/app"], fallback: "/app" });
}

/** The sign-in page: through the BFF (default), or the API's own cookie session. */
export function LoginPage() {
  return env.authMode === "bff" ? <BffLoginPage /> : <CookieLoginPage />;
}

/** Fallback sign-in against `/api/v1/auth/login` (VITE_AUTH_MODE=cookie). */
export function CookieLoginPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const state = (location.state ?? {}) as LoginLocationState;
  const { status, load, establish } = useSession();
  const form = useZodForm(signInSchema, { defaultValues: { email: "", password: "" } });
  const { errors, isSubmitting } = form.formState;
  const [notice, setNotice] = useState(state.notice ?? "");
  const [unverified, setUnverified] = useState("");
  const staffOffered = staffSignInOffered();
  const returnTo = returnPath(state.from);

  useEffect(() => {
    load();
  }, [load]);

  if (status === "signed_in") {
    return <Navigate to={returnTo} replace />;
  }

  const submit = form.handleSubmit(async (values) => {
    setNotice("");
    try {
      establish(await signIn(values));
      void navigate(returnTo, { replace: true });
    } catch (error) {
      if (error instanceof ApiError && error.code === "email_not_verified") {
        setUnverified(values.email);
      } else if (!applyFieldErrors(form, error)) {
        setNotice(messageOf(error));
      }
    }
  });

  if (unverified) {
    return (
      <AuthLayout title="Verify your email">
        <CheckEmail email={unverified} />
      </AuthLayout>
    );
  }

  return (
    <AuthLayout title="Sign in">
      <header className="auth-head">
        <p className="eyebrow">Welcome back</p>
        <h1>
          Sign in to <em>Connect Answer.</em>
        </h1>
        <p className="auth-sub">Use the business email you registered with.</p>
      </header>

      <form className="auth-form" onSubmit={(event) => void submit(event)} noValidate>
        <p className="auth-notice" role="status">
          {notice}
        </p>
        <AuthField
          id="login-email"
          type="email"
          label="Business email"
          autoComplete="username"
          inputMode="email"
          error={errors.email?.message}
          {...form.register("email", { onChange: () => form.clearErrors("email") })}
        />
        <PasswordField
          id="login-password"
          label="Password"
          autoComplete="current-password"
          error={errors.password?.message}
          {...form.register("password", { onChange: () => form.clearErrors("password") })}
        />
        <div className="auth-row">
          <Link className="auth-link" to="/forgot-password">
            Forgot password?
          </Link>
        </div>
        <button
          type="submit"
          className="button button-night button-lg auth-submit"
          disabled={isSubmitting}
        >
          {isSubmitting ? "Signing in..." : "Sign in"}
          {isSubmitting ? null : <ArrowIcon />}
        </button>
      </form>

      {staffOffered ? (
        <>
          <p className="auth-divider">
            <span>or</span>
          </p>
          <a className="button button-ghost button-lg auth-submit" href={`${env.adminUrl}/admin`}>
            Staff: sign in with Microsoft
          </a>
        </>
      ) : null}

      <p className="auth-switch">
        New to Connect Answer? <Link to="/register">Register your organization</Link>
      </p>
    </AuthLayout>
  );
}

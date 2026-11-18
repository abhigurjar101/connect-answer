import type { BffTenantChoice } from "@connect/auth-core";
import { signInSchema, useZodForm, type SignInValues } from "@connect/forms";
import { safeReturnPath } from "@connect/route-manifest";
import { ArrowIcon } from "@connect/ui-web";
import { useEffect, useRef, useState } from "react";
import { Link, Navigate, useLocation, useSearchParams } from "react-router";

import { useSession } from "../../app/session";
import { bff } from "../../lib/api";
import { AuthField, PasswordField } from "./AuthField";
import { AuthLayout } from "./AuthLayout";
import { CheckEmail } from "./CheckEmail";
import type { LoginLocationState } from "./LoginPage";

const SIGNIN_FAILED = "Sign-in did not complete. Try again.";

function returnPath(from: string | undefined): string {
  return safeReturnPath(from, { allowedPrefixes: ["/app"], fallback: "/app" });
}

/** Messages for the BFF's answers that are not a redirect. */
function messageFor(status: number, code: string, message: string): string {
  if (status === 0) return message;
  if (status === 401) return "That email and password don't match. Try again.";
  if (status === 429) return "Too many attempts. Wait a minute, then try again.";
  if (status === 403) return message || "This account can't sign in yet.";
  return code === "error" ? SIGNIN_FAILED : message || SIGNIN_FAILED;
}

/**
 * Sign-in through the BFF (Ory Hydra + PKCE). Without a `login_challenge` the page
 * starts the flow (`/bff/login?return_to=...`); Hydra then sends the browser back here
 * with `?login_challenge=...`, and the form answers it. The browser never sees a token.
 */
export function BffLoginPage() {
  const location = useLocation();
  const [params] = useSearchParams();
  const state = (location.state ?? {}) as LoginLocationState;
  const challenge = params.get("login_challenge") ?? "";
  const failed = params.get("error") === "signin_failed";
  const returnTo = returnPath(state.from);
  const { status, load } = useSession();

  const form = useZodForm(signInSchema, { defaultValues: { email: "", password: "" } });
  const { errors, isSubmitting } = form.formState;
  const [notice, setNotice] = useState(failed ? SIGNIN_FAILED : (state.notice ?? ""));
  const [tenants, setTenants] = useState<BffTenantChoice[] | null>(null);
  const [tenantKey, setTenantKey] = useState("");
  const [unverified, setUnverified] = useState("");
  const started = useRef(false);

  useEffect(() => {
    if (!challenge) load();
  }, [challenge, load]);

  // No challenge and nobody signed in: start the flow once, unless the last try failed.
  useEffect(() => {
    if (challenge || failed || started.current || status !== "signed_out") return;
    started.current = true;
    bff.startLogin(returnTo);
  }, [challenge, failed, status, returnTo]);

  if (!challenge && status === "signed_in") return <Navigate to={returnTo} replace />;

  const send = async (values: SignInValues, chosen?: string) => {
    setNotice("");
    const result = await bff.submitLogin({
      loginChallenge: challenge,
      email: values.email,
      password: values.password,
      tenantKey: chosen,
    });
    if (result.kind === "redirect") {
      window.location.assign(result.redirectTo);
      return;
    }
    if (result.kind === "choose_tenant") {
      setTenants(result.tenants);
      setTenantKey(result.tenants[0]?.key ?? "");
      return;
    }
    if (result.status === 403 && result.code === "email_not_verified") {
      setUnverified(values.email);
      return;
    }
    setNotice(messageFor(result.status, result.code, result.message));
  };

  const submit = form.handleSubmit((values) => send(values, tenants ? tenantKey : undefined));

  if (unverified) {
    return (
      <AuthLayout title="Verify your email">
        <CheckEmail email={unverified} />
      </AuthLayout>
    );
  }

  if (!challenge) {
    return (
      <AuthLayout title="Sign in">
        <header className="auth-head">
          <p className="eyebrow">Welcome back</p>
          <h1>
            Sign in to <em>Connect Answer.</em>
          </h1>
        </header>
        <p className="auth-notice" role="status">
          {failed || status === "unreachable"
            ? notice || "We couldn't reach Connect Answer. Check your connection, then try again."
            : "Taking you to sign-in..."}
        </p>
        <button
          type="button"
          className="button button-night button-lg auth-submit"
          onClick={() => bff.startLogin(returnTo)}
        >
          {failed ? "Try again" : "Continue to sign-in"}
          <ArrowIcon />
        </button>
        <p className="auth-switch">
          New to Connect Answer? <Link to="/register">Register your organization</Link>
        </p>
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
        <p className="auth-sub">
          {tenants ? "Your email opens more than one workspace. Choose one." : "Use the business email you registered with."}
        </p>
      </header>

      <form className="auth-form" onSubmit={(event) => void submit(event)} noValidate>
        <p className="auth-notice" role="status">
          {notice}
        </p>
        {tenants ? (
          <div className="auth-field">
            <label htmlFor="login-tenant">Workspace</label>
            <div className="auth-input auth-select">
              <select id="login-tenant" value={tenantKey} onChange={(event) => setTenantKey(event.target.value)}>
                {tenants.map((tenant) => (
                  <option key={tenant.key} value={tenant.key}>
                    {tenant.name}
                  </option>
                ))}
              </select>
            </div>
          </div>
        ) : null}
        <AuthField
          id="login-email"
          type="email"
          label="Business email"
          autoComplete="username"
          inputMode="email"
          readOnly={tenants !== null}
          error={errors.email?.message}
          {...form.register("email", { onChange: () => form.clearErrors("email") })}
        />
        <PasswordField
          id="login-password"
          label="Password"
          autoComplete="current-password"
          readOnly={tenants !== null}
          error={errors.password?.message}
          {...form.register("password", { onChange: () => form.clearErrors("password") })}
        />
        <div className="auth-row">
          <Link className="auth-link" to="/forgot-password">
            Forgot password?
          </Link>
        </div>
        <button type="submit" className="button button-night button-lg auth-submit" disabled={isSubmitting}>
          {isSubmitting ? "Signing in..." : tenants ? "Continue" : "Sign in"}
          {isSubmitting ? null : <ArrowIcon />}
        </button>
      </form>

      <p className="auth-switch">
        New to Connect Answer? <Link to="/register">Register your organization</Link>
      </p>
    </AuthLayout>
  );
}

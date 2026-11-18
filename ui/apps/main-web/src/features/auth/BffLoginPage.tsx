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
import { looksLikeCode, normalizeCode, recallOrganization, rememberOrganization } from "./organization";

const SIGNIN_FAILED = "Sign-in did not complete. Try again.";

function returnPath(from: string | undefined): string {
  return safeReturnPath(from, { allowedPrefixes: ["/app"], fallback: "/app" });
}

/** Messages for the BFF's answers that are not a redirect. */
function messageFor(status: number, code: string, message: string): string {
  if (status === 0) return message;
  if (status === 401) return "That email and password don't match. Try again.";
  if (status === 404) return "We don't recognize that organization code. Check it and try again.";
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
  // Each organization keeps its own accounts (D30): name it first (D33).
  const [organization, setOrganization] = useState(recallOrganization);
  const [organizationName, setOrganizationName] = useState("");
  const [organizationError, setOrganizationError] = useState("");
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

  /** Looks the code up, so the page shows where the person is signing in (blueprint 13). */
  const resolve = async (raw: string): Promise<string | null> => {
    const code = normalizeCode(raw);
    setOrganizationName("");
    if (!looksLikeCode(code)) {
      setOrganizationError("Enter your organization code, for example CA-7KQ2M9XA.");
      return null;
    }
    try {
      const found = await bff.organization(code);
      if (found === null) {
        setOrganizationError("We don't recognize that organization code. Check it and try again.");
        return null;
      }
      setOrganizationError("");
      setOrganizationName(found.name);
      return found.code;
    } catch {
      setOrganizationError("We couldn't reach the server. Check your connection and try again.");
      return null;
    }
  };

  const send = async (values: SignInValues) => {
    setNotice("");
    const code = await resolve(organization);
    if (code === null) return;
    const result = await bff.submitLogin({
      loginChallenge: challenge,
      organization: code,
      email: values.email,
      password: values.password,
    });
    if (result.kind === "redirect") {
      rememberOrganization(code);
      window.location.assign(result.redirectTo);
      return;
    }
    if (result.status === 403 && result.code === "email_not_verified") {
      setUnverified(values.email);
      return;
    }
    setNotice(messageFor(result.status, result.code, result.message));
  };

  const submit = form.handleSubmit((values) => send(values));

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
          {organizationName ? `Signing in to ${organizationName}.` : "Your organization code is in your welcome email."}
        </p>
      </header>

      <form className="auth-form" onSubmit={(event) => void submit(event)} noValidate>
        <p className="auth-notice" role="status">
          {notice}
        </p>
        <AuthField
          id="login-organization"
          label="Organization code"
          autoComplete="organization"
          autoCapitalize="characters"
          spellCheck={false}
          placeholder="CA-7KQ2M9XA"
          value={organization}
          error={organizationError || undefined}
          hint={organizationName ? `Signing in to ${organizationName}` : undefined}
          onChange={(event) => {
            setOrganization(event.target.value);
            setOrganizationError("");
            setOrganizationName("");
          }}
          onBlur={() => {
            if (organization.trim()) void resolve(organization);
          }}
        />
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
          <Link className="auth-link" to="/forgot-password" state={{ organization }}>
            Forgot password?
          </Link>
        </div>
        <button type="submit" className="button button-night button-lg auth-submit" disabled={isSubmitting}>
          {isSubmitting ? "Signing in..." : "Sign in"}
          {isSubmitting ? null : <ArrowIcon />}
        </button>
      </form>

      <p className="auth-switch">
        New to Connect Answer? <Link to="/register">Register your organization</Link>
      </p>
    </AuthLayout>
  );
}

import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";

import { useSession } from "../../app/providers";
import { ArrowIcon } from "../home/components/primitives";
import { AuthField, PasswordField } from "./AuthField";
import { AuthLayout } from "./AuthLayout";
import { CheckEmail } from "./CheckEmail";
import { AuthApiError, messageOf, signIn, staffSignInOffered } from "./api";
import { emailError, requiredError } from "./validation";

interface Errors {
  email?: string | undefined;
  password?: string | undefined;
}

/** What another page passes when it sends the person here. */
export interface LoginLocationState {
  from?: string;
  notice?: string;
}

/** Only ever return to a path inside the client workspace. */
function safeReturnPath(from: string | undefined): string {
  return from && from.startsWith("/app") ? from : "/app";
}

export function LoginPage() {
  const formRef = useRef<HTMLFormElement>(null);
  const navigate = useNavigate();
  const location = useLocation();
  const state = (location.state ?? {}) as LoginLocationState;
  const { status, load, establish } = useSession();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [errors, setErrors] = useState<Errors>({});
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState(state.notice ?? "");
  const [unverified, setUnverified] = useState("");
  const staffOffered = staffSignInOffered();
  const returnTo = safeReturnPath(state.from);

  useEffect(() => {
    load();
  }, [load]);

  if (status === "signed_in") {
    return <Navigate to={returnTo} replace />;
  }

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setNotice("");
    const found: Errors = {
      email: emailError(email),
      password: requiredError(password, "Enter your password."),
    };
    setErrors(found);
    if (found.email || found.password) {
      requestAnimationFrame(() =>
        formRef.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus(),
      );
      return;
    }
    setBusy(true);
    try {
      establish(await signIn({ email: email.trim(), password }));
      void navigate(returnTo, { replace: true });
    } catch (error) {
      if (error instanceof AuthApiError && error.code === "email_not_verified") {
        setUnverified(email.trim());
      } else {
        setNotice(messageOf(error));
      }
    } finally {
      setBusy(false);
    }
  };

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

      <form className="auth-form" ref={formRef} onSubmit={submit} noValidate>
        <p className="auth-notice" role="status">
          {notice}
        </p>
        <AuthField
          id="login-email"
          name="email"
          type="email"
          label="Business email"
          autoComplete="username"
          inputMode="email"
          value={email}
          error={errors.email}
          onChange={(event) => {
            setEmail(event.target.value);
            setErrors((current) => ({ ...current, email: undefined }));
          }}
        />
        <PasswordField
          id="login-password"
          name="password"
          label="Password"
          autoComplete="current-password"
          value={password}
          error={errors.password}
          onChange={(event) => {
            setPassword(event.target.value);
            setErrors((current) => ({ ...current, password: undefined }));
          }}
        />
        <div className="auth-row">
          <Link className="auth-link" to="/forgot-password">
            Forgot password?
          </Link>
        </div>
        <button type="submit" className="button button-night button-lg auth-submit" disabled={busy}>
          {busy ? "Signing in..." : "Sign in"}
          {busy ? null : <ArrowIcon />}
        </button>
      </form>

      {staffOffered ? (
        <>
          <p className="auth-divider">
            <span>or</span>
          </p>
          <Link className="button button-ghost button-lg auth-submit" to="/admin">
            Staff: sign in with Microsoft
          </Link>
        </>
      ) : null}

      <p className="auth-switch">
        New to Connect Answer? <Link to="/register">Register your organization</Link>
      </p>
    </AuthLayout>
  );
}

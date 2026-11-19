import { useState } from "react";
import type { FormEvent } from "react";
import { Link, useLocation } from "react-router";

import { ArrowIcon } from "@connect/ui-web";
import { AuthField } from "./AuthField";
import { AuthLayout } from "./AuthLayout";
import { forgotPassword, messageOf } from "./api";
import { looksLikeCode, normalizeCode, recallOrganization } from "./organization";
import { emailError } from "./validation";

export function ForgotPasswordPage() {
  const location = useLocation();
  const fromLogin = (location.state as { organization?: string } | null)?.organization ?? "";
  // Each organization keeps its own accounts (D30): the reset is for one of them (D33).
  const [organization, setOrganization] = useState(() => fromLogin || recallOrganization());
  const [organizationError, setOrganizationError] = useState<string | undefined>();
  const [email, setEmail] = useState("");
  const [error, setError] = useState<string | undefined>();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [sentTo, setSentTo] = useState("");

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const badCode = looksLikeCode(organization)
      ? undefined
      : "Enter your organization code. You'll find it in your welcome email.";
    setOrganizationError(badCode);
    const found = emailError(email);
    setError(found);
    if (found || badCode) return;
    setBusy(true);
    setNotice("");
    try {
      await forgotPassword(normalizeCode(organization), email.trim());
      setSentTo(email.trim());
    } catch (caught) {
      setNotice(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  if (sentTo) {
    return (
      <AuthLayout title="Check your email">
        <header className="auth-head">
          <p className="eyebrow">Reset your password</p>
          <h1>
            Check your <em>email.</em>
          </h1>
          <p className="auth-sub">
            If <strong>{sentTo}</strong> has an account, we sent it a link to choose a new
            password. The link works once and lasts 1 hour.
          </p>
        </header>
        <ul className="auth-steps">
          <li>Look in your spam or junk folder if it isn&apos;t in your inbox.</li>
          <li>No email after a few minutes? The address may not be the one you registered.</li>
        </ul>
        <p className="auth-switch">
          <Link to="/login">Back to sign in</Link>
        </p>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout title="Forgot password">
      <header className="auth-head">
        <p className="eyebrow">Reset your password</p>
        <h1>
          Forgot your <em>password?</em>
        </h1>
        <p className="auth-sub">
          Enter your organization code and business email, and we&apos;ll send you a reset link.
        </p>
      </header>
      <form className="auth-form" onSubmit={submit} noValidate>
        <AuthField
          id="forgot-organization"
          name="organization"
          label="Organization code"
          autoComplete="organization"
          autoCapitalize="characters"
          spellCheck={false}
          placeholder="CA-XXXXXXXX"
          hint="It's in your welcome email."
          value={organization}
          error={organizationError}
          onChange={(event) => {
            setOrganization(event.target.value);
            setOrganizationError(undefined);
          }}
        />
        <AuthField
          id="forgot-email"
          name="email"
          type="email"
          label="Business email"
          autoComplete="username"
          inputMode="email"
          value={email}
          error={error}
          onChange={(event) => {
            setEmail(event.target.value);
            setError(undefined);
          }}
        />
        <button type="submit" className="button button-night button-lg auth-submit" disabled={busy}>
          {busy ? "Sending..." : "Send reset link"}
          {busy ? null : <ArrowIcon />}
        </button>
        <p className="auth-notice" role="status">
          {notice}
        </p>
      </form>
      <p className="auth-switch">
        Remembered it? <Link to="/login">Sign in</Link>
      </p>
    </AuthLayout>
  );
}

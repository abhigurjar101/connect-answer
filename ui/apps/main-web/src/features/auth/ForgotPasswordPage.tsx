import { useState } from "react";
import type { FormEvent } from "react";
import { Link } from "react-router";

import { ArrowIcon } from "@connect/ui-web";
import { AuthField } from "./AuthField";
import { AuthLayout } from "./AuthLayout";
import { forgotPassword, messageOf } from "./api";

import { emailError } from "./validation";

export function ForgotPasswordPage() {
  // No organization code (D41): each organization where this email has an account sends
  // its own reset link.
  const [email, setEmail] = useState("");
  const [error, setError] = useState<string | undefined>();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [sentTo, setSentTo] = useState("");

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const found = emailError(email);
    setError(found);
    if (found) return;
    setBusy(true);
    setNotice("");
    try {
      await forgotPassword("", email.trim());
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
            password. The link works once and lasts 1 hour. If you belong to more than one
            organization, you get one email for each.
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
          Enter the email you sign in with, and we&apos;ll send you a reset link.
        </p>
      </header>
      <form className="auth-form" onSubmit={submit} noValidate>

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

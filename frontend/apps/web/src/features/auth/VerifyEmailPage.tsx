import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";

import { AuthField } from "./AuthField";
import { AuthLayout } from "./AuthLayout";
import { messageOf, resendVerification, takeTokenFromHash, verifyEmail } from "./api";
import type { LoginLocationState } from "./LoginPage";
import { emailError } from "./validation";

type Stage = "checking" | "failed";

/**
 * One verification per page load. The token is read once and removed from the
 * address bar, and the request is shared, so a repeated effect cannot spend the
 * single-use token twice.
 */
let attempt: Promise<void> | undefined;

function verifyOnce(): Promise<void> {
  if (!attempt) {
    const token = takeTokenFromHash();
    attempt = token ? verifyEmail(token) : Promise.reject(new Error("no token"));
  }
  return attempt;
}

export function VerifyEmailPage() {
  const navigate = useNavigate();
  const [stage, setStage] = useState<Stage>("checking");
  const [email, setEmail] = useState("");
  const [error, setError] = useState<string | undefined>();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let current = true;
    verifyOnce().then(
      () => {
        if (!current) return;
        const state: LoginLocationState = {
          notice: "Your email is verified. Sign in to set up your organization.",
        };
        void navigate("/login", { replace: true, state });
      },
      () => {
        if (current) setStage("failed");
      },
    );
    return () => {
      current = false;
    };
  }, [navigate]);

  const resend = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const found = emailError(email);
    setError(found);
    if (found) return;
    setBusy(true);
    setNotice("");
    try {
      await resendVerification(email.trim());
      setNotice("If that address is waiting to be verified, a new link is on its way.");
    } catch (caught) {
      setNotice(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  if (stage === "checking") {
    return (
      <AuthLayout title="Verifying your email">
        <header className="auth-head">
          <p className="eyebrow">One moment</p>
          <h1>
            Verifying your <em>email.</em>
          </h1>
          <p className="auth-sub" role="status">
            This takes a second.
          </p>
        </header>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout title="Link not valid">
      <header className="auth-head">
        <p className="eyebrow">Verify your email</p>
        <h1>
          This link <em>isn&apos;t valid any more.</em>
        </h1>
        <p className="auth-sub">
          A verification link works once and lasts 24 hours. If you already verified, just sign
          in. Otherwise, ask for a new link.
        </p>
      </header>
      <form className="auth-form" onSubmit={resend} noValidate>
        <AuthField
          id="verify-email"
          name="email"
          type="email"
          label="Business email"
          autoComplete="email"
          inputMode="email"
          value={email}
          error={error}
          onChange={(event) => {
            setEmail(event.target.value);
            setError(undefined);
          }}
        />
        <button type="submit" className="button button-night button-lg auth-submit" disabled={busy}>
          {busy ? "Sending..." : "Send a new link"}
        </button>
        <p className="auth-notice" role="status">
          {notice}
        </p>
      </form>
      <p className="auth-switch">
        Already verified? <Link to="/login">Sign in</Link>
      </p>
    </AuthLayout>
  );
}

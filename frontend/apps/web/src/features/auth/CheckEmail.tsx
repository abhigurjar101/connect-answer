import { useState } from "react";
import { Link } from "react-router-dom";

import { messageOf, resendVerification } from "./api";

/** Shown after registering, and when sign-in finds the email is not verified yet. */
export function CheckEmail({ email }: { email: string }) {
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");

  const resend = async () => {
    setBusy(true);
    setNotice("");
    try {
      await resendVerification(email);
      setNotice("If that address can receive a link, a new one is on its way.");
    } catch (error) {
      setNotice(messageOf(error));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <header className="auth-head">
        <p className="eyebrow">Step 2 of 2 · Verify your email</p>
        <h1>
          Check your <em>email.</em>
        </h1>
        <p className="auth-sub">
          We sent a verification link to <strong>{email}</strong>. Open it to finish, then sign
          in. The link works for 24 hours.
        </p>
      </header>
      <ul className="auth-steps">
        <li>Look in your spam or junk folder if it isn&apos;t in your inbox.</li>
        <li>If you already have an account with this address, the email says so instead.</li>
      </ul>
      <button
        type="button"
        className="button button-ghost button-lg auth-submit"
        onClick={() => void resend()}
        disabled={busy}
      >
        {busy ? "Sending..." : "Send the link again"}
      </button>
      <p className="auth-notice" role="status">
        {notice}
      </p>
      <p className="auth-switch">
        Already verified? <Link to="/login">Sign in</Link>
      </p>
    </>
  );
}

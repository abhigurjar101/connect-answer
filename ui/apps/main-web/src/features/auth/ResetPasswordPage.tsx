import { useState } from "react";
import type { FormEvent } from "react";
import { Link } from "react-router";

import { ArrowIcon } from "@connect/ui-web";
import { PasswordChecklist, PasswordField } from "./AuthField";
import { AuthLayout } from "./AuthLayout";
import { ApiError, messageOf, resetPassword, takeLinkFromHash } from "./api";
import { bff } from "../../lib/api";
import { keepNotice } from "./loginNotice";
import { rememberOrganization } from "./organization";
import { newPasswordError } from "./validation";

/** Read once per page load and kept out of the address bar from then on. */
let pageLink: { token: string; organization: string } | undefined;

function linkForThisPage(): { token: string; organization: string } {
  pageLink ??= takeLinkFromHash();
  return pageLink;
}

export function ResetPasswordPage() {
  const [{ token, organization }] = useState(linkForThisPage);
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | undefined>();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [expired, setExpired] = useState(!token || !organization);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const found = newPasswordError(password);
    setError(found);
    if (found) return;
    setBusy(true);
    setNotice("");
    try {
      await resetPassword(organization, token, password);
      rememberOrganization(organization);
      pageLink = { token: "", organization: "" };
      // Straight to a new sign-in: a session this browser still had is being ended, and
      // must not carry the person back into the workspace.
      keepNotice("Your password is changed. Sign in with the new one.");
      bff.startLogin("/app");
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "invalid_token") {
        setExpired(true);
      } else {
        setNotice(messageOf(caught));
      }
    } finally {
      setBusy(false);
    }
  };

  if (expired) {
    return (
      <AuthLayout title="Link not valid">
        <header className="auth-head">
          <p className="eyebrow">Reset your password</p>
          <h1>
            This link <em>isn&apos;t valid any more.</em>
          </h1>
          <p className="auth-sub">
            A reset link works once and lasts 1 hour. Ask for a new one and use the newest email.
          </p>
        </header>
        <Link className="button button-night button-lg auth-submit" to="/forgot-password">
          Send a new link
          <ArrowIcon />
        </Link>
        <p className="auth-switch">
          <Link to="/login">Back to sign in</Link>
        </p>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout title="Choose a new password">
      <header className="auth-head">
        <p className="eyebrow">Reset your password</p>
        <h1>
          Choose a new <em>password.</em>
        </h1>
        <p className="auth-sub">Saving it signs you out on every device.</p>
      </header>
      <form className="auth-form" onSubmit={submit} noValidate>
        <PasswordField
          id="reset-password"
          name="password"
          label="New password"
          autoComplete="new-password"
          value={password}
          error={error}
          onChange={(event) => {
            setPassword(event.target.value);
            setError(undefined);
          }}
        />
        <PasswordChecklist password={password} />
        <button type="submit" className="button button-night button-lg auth-submit" disabled={busy}>
          {busy ? "Saving..." : "Save new password"}
          {busy ? null : <ArrowIcon />}
        </button>
        <p className="auth-notice" role="status">
          {notice}
        </p>
      </form>
    </AuthLayout>
  );
}

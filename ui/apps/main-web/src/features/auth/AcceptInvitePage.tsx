import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { Link, useNavigate } from "react-router";

import { ArrowIcon } from "@connect/ui-web";
import { AuthField, PasswordChecklist, PasswordField } from "./AuthField";
import { AuthLayout } from "./AuthLayout";
import {
  ApiError,
  acceptInvitation,
  fetchTermsVersion,
  messageOf,
  previewInvitation,
  takeLinkFromHash,
  type InvitationPreview,
} from "./api";
import type { LoginLocationState } from "./LoginPage";
import { rememberOrganization } from "./organization";
import { fullNameError, newPasswordError } from "./validation";

const roleText: Record<string, string> = {
  admin: "a Tenant Administrator",
  member: "a Member",
};

/** Read once per page load and kept out of the address bar from then on. */
let pageLink: { token: string; organization: string } | undefined;
let pagePreview: Promise<InvitationPreview> | undefined;

function previewOnce(): { token: string; organization: string; preview: Promise<InvitationPreview> } {
  pageLink ??= takeLinkFromHash();
  const { token, organization } = pageLink;
  pagePreview ??=
    token && organization
      ? previewInvitation(organization, token)
      : Promise.reject(new ApiError(400, "invalid_token", "no token"));
  return { token, organization, preview: pagePreview };
}

interface Errors {
  fullName?: string | undefined;
  password?: string | undefined;
  terms?: string | undefined;
}

export function AcceptInvitePage() {
  const navigate = useNavigate();
  const formRef = useRef<HTMLFormElement>(null);
  const [{ token, organization }] = useState(() => previewOnce());
  const [invitation, setInvitation] = useState<InvitationPreview | null>(null);
  const [invalid, setInvalid] = useState(false);
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [accepted, setAccepted] = useState(false);
  const [errors, setErrors] = useState<Errors>({});
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let current = true;
    previewOnce().preview.then(
      (found) => {
        if (current) setInvitation(found);
      },
      () => {
        if (current) setInvalid(true);
      },
    );
    return () => {
      current = false;
    };
  }, []);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!invitation) return;
    setNotice("");
    if (invitation.needs_account) {
      const found: Errors = {
        fullName: fullNameError(fullName),
        password: newPasswordError(password),
        terms: accepted ? undefined : "Accept the terms to continue.",
      };
      setErrors(found);
      if (Object.values(found).some(Boolean)) {
        requestAnimationFrame(() =>
          formRef.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus(),
        );
        return;
      }
    }
    setBusy(true);
    try {
      if (invitation.needs_account) {
        await acceptInvitation({
          organization,
          token,
          fullName: fullName.trim(),
          password,
          acceptTerms: accepted,
          termsVersion: await fetchTermsVersion(),
        });
      } else {
        await acceptInvitation({ organization, token });
      }
      rememberOrganization(organization);
      pageLink = { token: "", organization: "" };
      const state: LoginLocationState = {
        notice: `You joined ${invitation.organization_name}. Sign in to open it.`,
      };
      void navigate("/login", { replace: true, state });
    } catch (caught) {
      if (caught instanceof ApiError && caught.code === "invalid_token") {
        setInvalid(true);
      } else {
        setNotice(messageOf(caught));
      }
    } finally {
      setBusy(false);
    }
  };

  if (invalid) {
    return (
      <AuthLayout title="Invitation not valid">
        <header className="auth-head">
          <p className="eyebrow">Invitation</p>
          <h1>
            This invitation <em>isn&apos;t valid any more.</em>
          </h1>
          <p className="auth-sub">
            An invitation link works once and lasts 7 days. Ask the person who invited you to send
            a new one. If they sent more than one, use the newest email.
          </p>
        </header>
        <p className="auth-switch">
          Already joined? <Link to="/login">Sign in</Link>
        </p>
      </AuthLayout>
    );
  }

  if (!invitation) {
    return (
      <AuthLayout title="Opening your invitation">
        <header className="auth-head">
          <p className="eyebrow">Invitation</p>
          <h1>
            Opening your <em>invitation.</em>
          </h1>
          <p className="auth-sub" role="status">
            This takes a second.
          </p>
        </header>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout title="Accept invitation">
      <header className="auth-head">
        <p className="eyebrow">Invitation</p>
        <h1>
          Join <em>{invitation.organization_name}.</em>
        </h1>
        <p className="auth-sub">
          You were invited as {roleText[invitation.role] ?? invitation.role}, using{" "}
          <strong>{invitation.email}</strong>.{" "}
          {invitation.needs_account
            ? "Choose your name and a password to create your account."
            : "You already have an account, so accepting just adds this organization to it."}
        </p>
      </header>

      <form className="auth-form" ref={formRef} onSubmit={submit} noValidate>
        {invitation.needs_account ? (
          <>
            <AuthField
              id="invite-name"
              name="fullName"
              label="Your full name"
              autoComplete="name"
              value={fullName}
              error={errors.fullName}
              onChange={(event) => {
                setFullName(event.target.value);
                setErrors((existing) => ({ ...existing, fullName: undefined }));
              }}
            />
            <PasswordField
              id="invite-password"
              name="password"
              label="Password"
              autoComplete="new-password"
              value={password}
              error={errors.password}
              onChange={(event) => {
                setPassword(event.target.value);
                setErrors((existing) => ({ ...existing, password: undefined }));
              }}
            />
            <PasswordChecklist password={password} />
            <div className="auth-consent" data-invalid={errors.terms ? "true" : undefined}>
              <label htmlFor="invite-terms">
                <input
                  id="invite-terms"
                  type="checkbox"
                  checked={accepted}
                  aria-invalid={errors.terms ? true : undefined}
                  aria-describedby={errors.terms ? "invite-terms-error" : undefined}
                  onChange={(event) => {
                    setAccepted(event.target.checked);
                    setErrors((existing) => ({ ...existing, terms: undefined }));
                  }}
                />
                <span>I agree to the Terms of Service and Privacy Policy.</span>
              </label>
              {errors.terms ? (
                <p className="auth-error" id="invite-terms-error">
                  {errors.terms}
                </p>
              ) : null}
            </div>
          </>
        ) : null}
        <button type="submit" className="button button-night button-lg auth-submit" disabled={busy}>
          {busy ? "Joining..." : "Accept invitation"}
          {busy ? null : <ArrowIcon />}
        </button>
        <p className="auth-notice" role="status">
          {notice}
        </p>
      </form>
      <p className="auth-switch">
        Not expecting this? You can close this page and nothing changes.
      </p>
    </AuthLayout>
  );
}

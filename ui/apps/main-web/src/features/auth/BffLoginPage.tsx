import { getPasskey, passkeyCancelled, passkeysSupported, type BffOrganization } from "@connect/auth-core";
import { signInSchema, useZodForm, type SignInValues } from "@connect/forms";
import { safeReturnPath } from "@connect/route-manifest";
import { ArrowIcon } from "@connect/ui-web";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, Navigate, useLocation, useSearchParams } from "react-router";

import { useSession } from "../../app/session";
import { bff } from "../../lib/api";
import { AuthField, PasswordField } from "./AuthField";
import { AuthLayout } from "./AuthLayout";
import { CheckEmail } from "./CheckEmail";
import type { LoginLocationState } from "./LoginPage";
import { dropNotice, keepNotice, keptNotice } from "./loginNotice";
import { looksLikeCode, normalizeCode, rememberOrganization } from "./organization";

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
  const [notice, setNotice] = useState(() =>
    failed ? SIGNIN_FAILED : (state.notice ?? (challenge ? keptNotice() : "")),
  );
  // The organization comes from the email (D41). A code is optional, for someone who wants
  // to name one; the choice after a password that is right in several is made below.
  const [showCode, setShowCode] = useState(false);
  const [organization, setOrganization] = useState("");
  const [choices, setChoices] = useState<{ organizations: BffOrganization[]; values: SignInValues } | null>(null);
  const [chosen, setChosen] = useState("");
  const [choosing, setChoosing] = useState(false);
  const [organizationName, setOrganizationName] = useState("");
  const [organizationError, setOrganizationError] = useState("");
  const [unverified, setUnverified] = useState("");
  // After a right password, for people with an authenticator app (D39).
  const [mfa, setMfa] = useState<{ ticket: string; organization: string } | null>(null);
  const [mfaCode, setMfaCode] = useState("");
  const [recovery, setRecovery] = useState(false);
  const [mfaBusy, setMfaBusy] = useState(false);
  const [passkeyBusy, setPasskeyBusy] = useState(false);
  const [canUsePasskey] = useState(passkeysSupported);
  const started = useRef(false);

  useEffect(() => {
    if (!challenge) load();
    else dropNotice();
  }, [challenge, load]);

  // No challenge and nobody signed in: start the flow once, unless the last try failed.
  useEffect(() => {
    if (challenge || failed || started.current || status !== "signed_out") return;
    started.current = true;
    if (state.notice) keepNotice(state.notice);
    bff.startLogin(returnTo);
  }, [challenge, failed, status, returnTo, state.notice]);

  if (!challenge && status === "signed_in") return <Navigate to={returnTo} replace />;

  /** Looks the code up, so the page shows where the person is signing in (blueprint 13). */
  const resolve = async (raw: string): Promise<string | null> => {
    const code = normalizeCode(raw);
    setOrganizationName("");
    if (!looksLikeCode(code)) {
      setOrganizationError("Enter your organization code. You'll find it in your welcome email.");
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

  const send = async (values: SignInValues, picked = "") => {
    setNotice("");
    let code = picked;
    if (!code && showCode && organization.trim()) {
      const found = await resolve(organization);
      if (found === null) return;
      code = found;
    }
    const result = await bff.submitLogin({
      loginChallenge: challenge,
      organization: code,
      email: values.email,
      password: values.password,
    });
    if (result.kind === "redirect") {
      if (code) rememberOrganization(code);
      window.location.assign(result.redirectTo);
      return;
    }
    if (result.kind === "choose") {
      setChoices({ organizations: result.organizations, values });
      setChosen(result.organizations[0]?.code ?? "");
      return;
    }
    if (result.kind === "mfa") {
      setChoices(null);
      setMfa({ ticket: result.ticket, organization: code });
      setMfaCode("");
      return;
    }
    if (result.status === 403 && result.code === "email_not_verified") {
      setUnverified(values.email);
      return;
    }
    setNotice(messageFor(result.status, result.code, result.message));
  };

  const submit = form.handleSubmit((values) => send(values));

  /** A passkey alone (D40): it says which organization it belongs to (D41). */
  const signInWithPasskey = async () => {
    setNotice("");
    setPasskeyBusy(true);
    try {
      const asked = await bff.passkeyOptions({ loginChallenge: challenge });
      if (asked === null) {
        setNotice(SIGNIN_FAILED);
        return;
      }
      const credential = await getPasskey(asked.options);
      const result = await bff.submitPasskey({ loginChallenge: challenge, ticket: asked.ticket, credential });
      if (result.kind === "redirect") {
        window.location.assign(result.redirectTo);
        return;
      }
      if (result.kind === "error" && result.status === 401) {
        setNotice(
          /expired/i.test(result.message)
            ? "That took too long. Try again."
            : "That passkey isn't set up for Connect Answer. Sign in with your password, then add a passkey under Your account.",
        );
        return;
      }
      if (result.kind === "error") setNotice(messageFor(result.status, result.code, result.message));
    } catch (caught) {
      setNotice(
        passkeyCancelled(caught)
          ? "Passkey sign-in was cancelled. Try again, or use your password."
          : "We couldn't use a passkey on this device. Sign in with your password instead.",
      );
    } finally {
      setPasskeyBusy(false);
    }
  };

  const sendCode = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!mfa) return;
    const code = mfaCode.trim();
    if (!code) {
      setNotice(recovery ? "Enter one of your recovery codes." : "Enter the 6-digit code from your app.");
      return;
    }
    setNotice("");
    setMfaBusy(true);
    try {
      const result = await bff.submitMfa({ loginChallenge: challenge, ticket: mfa.ticket, code });
      if (result.kind === "redirect") {
        if (mfa.organization) rememberOrganization(mfa.organization);
        window.location.assign(result.redirectTo);
        return;
      }
      if (result.kind === "error" && result.status === 401 && /expired/i.test(result.message)) {
        // The five minutes between the password and the code ran out: start over.
        setMfa(null);
        setNotice("That took too long. Sign in again.");
        return;
      }
      if (result.kind === "error" && result.status === 401) {
        setNotice(
          recovery
            ? "That recovery code isn't right, or it was used already."
            : "That code isn't right. Try the newest code in your app.",
        );
        return;
      }
      if (result.kind === "error") setNotice(messageFor(result.status, result.code, result.message));
    } finally {
      setMfaBusy(false);
    }
  };

  if (choices && !mfa) {
    const pick = async (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      if (!chosen) return;
      setChoosing(true);
      try {
        await send(choices.values, chosen);
      } finally {
        setChoosing(false);
      }
    };
    return (
      <AuthLayout title="Choose your organization">
        <header className="auth-head">
          <p className="eyebrow">Welcome back</p>
          <h1>
            Choose your <em>organization.</em>
          </h1>
          <p className="auth-sub">
            Your account <strong>{choices.values.email}</strong> belongs to more than one organization. Which
            one do you want to work in now?
          </p>
        </header>
        <form className="auth-form" onSubmit={(event) => void pick(event)} noValidate>
          <p className="auth-notice" role="status">
            {notice}
          </p>
          <div className="auth-field">
            <label htmlFor="login-choose">Organization</label>
            <div className="auth-input auth-select">
              <select id="login-choose" value={chosen} onChange={(event) => setChosen(event.target.value)}>
                {choices.organizations.map((item) => (
                  <option key={item.code} value={item.code}>
                    {item.name}
                  </option>
                ))}
              </select>
            </div>
          </div>
          <button type="submit" className="button button-night button-lg auth-submit" disabled={choosing}>
            {choosing ? "Signing in..." : "Continue"}
            {choosing ? null : <ArrowIcon />}
          </button>
        </form>
        <p className="auth-switch">
          <button
            type="button"
            className="auth-link"
            onClick={() => {
              setChoices(null);
              setNotice("");
            }}
          >
            Back to email and password
          </button>
        </p>
      </AuthLayout>
    );
  }

  if (mfa) {
    return (
      <AuthLayout title="Sign in">
        <header className="auth-head">
          <p className="eyebrow">Two-step sign-in</p>
          <h1>
            Enter your <em>code.</em>
          </h1>
          <p className="auth-sub">
            {recovery
              ? "Type one of the recovery codes you saved when you turned on two-step sign-in. Each works once."
              : "Open your authenticator app and type the 6-digit code for Connect Answer."}
          </p>
        </header>
        <form className="auth-form" onSubmit={(event) => void sendCode(event)} noValidate>
          <p className="auth-notice" role="status">
            {notice}
          </p>
          <AuthField
            id="login-mfa-code"
            label={recovery ? "Recovery code" : "Code from your app"}
            autoComplete="one-time-code"
            inputMode={recovery ? "text" : "numeric"}
            spellCheck={false}
            placeholder={recovery ? "abcde-fghjk" : "123456"}
            value={mfaCode}
            onChange={(event) => setMfaCode(event.target.value)}
          />
          <div className="auth-row">
            <button
              type="button"
              className="auth-link"
              onClick={() => {
                setRecovery((value) => !value);
                setMfaCode("");
                setNotice("");
              }}
            >
              {recovery ? "Use the code from my app" : "Use a recovery code instead"}
            </button>
          </div>
          <button type="submit" className="button button-night button-lg auth-submit" disabled={mfaBusy}>
            {mfaBusy ? "Checking..." : "Continue"}
            {mfaBusy ? null : <ArrowIcon />}
          </button>
        </form>
        <p className="auth-switch">
          <button
            type="button"
            className="auth-link"
            onClick={() => {
              setMfa(null);
              setNotice("");
            }}
          >
            Back to email and password
          </button>
        </p>
      </AuthLayout>
    );
  }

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
          {organizationName ? `Signing in to ${organizationName}.` : "Use the email and password for your account."}
        </p>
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
        {showCode ? (
          <AuthField
            id="login-organization"
            label="Organization code (optional)"
            autoComplete="organization"
            autoCapitalize="characters"
            spellCheck={false}
            placeholder="CA-XXXXXXXX"
            value={organization}
            error={organizationError || undefined}
            hint={organizationName ? `Signing in to ${organizationName}` : "Only to pick one organization when you belong to several."}
            onChange={(event) => {
              setOrganization(event.target.value);
              setOrganizationError("");
              setOrganizationName("");
            }}
            onBlur={() => {
              if (organization.trim()) void resolve(organization);
            }}
          />
        ) : null}
        <div className="auth-row auth-row-split">
          {showCode ? (
            <span />
          ) : (
            <button type="button" className="auth-link" onClick={() => setShowCode(true)}>
              I have an organization code
            </button>
          )}
          <Link className="auth-link" to="/forgot-password">
            Forgot password?
          </Link>
        </div>
        <button type="submit" className="button button-night button-lg auth-submit" disabled={isSubmitting}>
          {isSubmitting ? "Signing in..." : "Sign in"}
          {isSubmitting ? null : <ArrowIcon />}
        </button>
      </form>

      {canUsePasskey ? (
        <>
          <p className="auth-divider">or</p>
          <button
            type="button"
            className="button button-secondary button-lg auth-submit"
            disabled={passkeyBusy || isSubmitting}
            onClick={() => void signInWithPasskey()}
          >
            {passkeyBusy ? "Waiting for your passkey..." : "Sign in with a passkey"}
          </button>
        </>
      ) : null}

      <p className="auth-switch">
        New to Connect Answer? <Link to="/register">Register your organization</Link>
      </p>
    </AuthLayout>
  );
}

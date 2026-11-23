import { useEffect, useState } from "react";
import type { FormEvent } from "react";

import { useToast } from "@connect/ui-web";

import { useSession } from "../../app/session";
import { messageOf } from "../../lib/api";
import {
  confirmAuthenticator,
  fetchMfa,
  replaceRecoveryCodes,
  startAuthenticator,
  turnOffAuthenticator,
  type AuthenticatorSetup,
  type MfaStatus,
} from "./api";
import { Field } from "./fields";
import { Loading } from "./Loading";
import { PasskeysSection } from "./PasskeysSection";
import { QrCode } from "./QrCode";

type Step =
  | { kind: "status" }
  | { kind: "setup"; setup: AuthenticatorSetup }
  | { kind: "codes"; codes: string[]; replaced: boolean }
  | { kind: "confirm"; action: "off" | "codes" };

/**
 * Two-step sign-in for the signed-in person (D39): an authenticator app, and recovery codes
 * for when the phone is not at hand. Turning it off or getting new codes needs a current code.
 */
export function SecurityPage() {
  const { session } = useSession();
  const [status, setStatus] = useState<MfaStatus | null>(null);
  const [step, setStep] = useState<Step>({ kind: "status" });
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const toast = useToast();

  useEffect(() => {
    let current = true;
    setLoadError("");
    fetchMfa()
      .then((found) => {
        if (current) setStatus(found);
      })
      .catch((caught: unknown) => {
        if (current) setLoadError(messageOf(caught));
      });
    return () => {
      current = false;
    };
  }, [attempt]);

  /** Runs one click. A failure shows in a toast; the code the person typed stays in the field. */
  const run = async (action: () => Promise<void>, failed: string, retry?: () => void) => {
    setBusy(true);
    try {
      await action();
    } catch (caught) {
      const text = `${failed} ${messageOf(caught)}`;
      if (retry) toast.error(text, { label: "Try again", run: retry });
      else toast.error(text);
    } finally {
      setBusy(false);
    }
  };

  const begin = (): Promise<void> =>
    run(
      async () => {
        setStep({ kind: "setup", setup: await startAuthenticator() });
        setCode("");
      },
      "Two-step sign-in setup didn't start.",
      () => void begin(),
    );

  // The forms below send a code from the app. They offer no "Try again": a wrong code fails
  // the same way again, and each code works once, so the person types the current one.
  const confirm = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void run(async () => {
      const { recovery_codes } = await confirmAuthenticator(code.trim());
      setStatus({ authenticator: true, recovery_codes_left: recovery_codes.length });
      setStep({ kind: "codes", codes: recovery_codes, replaced: false });
      setCode("");
    }, "Two-step sign-in was not turned on.");
  };

  const act = (event: FormEvent<HTMLFormElement>, action: "off" | "codes") => {
    event.preventDefault();
    void run(
      async () => {
        if (action === "off") {
          setStatus(await turnOffAuthenticator(code.trim()));
          setStep({ kind: "status" });
          toast.success("Two-step sign-in is off. Signing in now needs only your password.");
        } else {
          const { recovery_codes } = await replaceRecoveryCodes(code.trim());
          setStatus({ authenticator: true, recovery_codes_left: recovery_codes.length });
          setStep({ kind: "codes", codes: recovery_codes, replaced: true });
        }
        setCode("");
      },
      action === "off" ? "Two-step sign-in is still on." : "You did not get new recovery codes.",
    );
  };

  const download = (codes: string[]) => {
    const text = [
      "Connect Answer recovery codes",
      session?.user.email ?? "",
      "",
      "Each code works once, in place of a code from your app.",
      "",
      ...codes,
      "",
    ].join("\n");
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
    link.download = "connect-answer-recovery-codes.txt";
    link.click();
    URL.revokeObjectURL(link.href);
  };

  return (
    <section className="panel">
      <h1>Sign-in security</h1>
      <p className="lede">
        Two-step sign-in asks for a code from an app on your phone after your password, so a
        stolen password alone cannot get into your account. A passkey does both in one step.
      </p>

      {status === null ? (
        <Loading
          what="Your sign-in security"
          error={loadError}
          onRetry={() => setAttempt((count) => count + 1)}
        />
      ) : null}

      {status && step.kind === "status" ? (
        <div className="ws-security">
          <div className="ws-security-row">
            <div>
              <h2>Authenticator app</h2>
              <p className="ws-muted">
                {status.authenticator
                  ? `On. ${status.recovery_codes_left} of 10 recovery codes left.`
                  : "Off. Use Microsoft Authenticator, Google Authenticator, 1Password or any app that shows 6-digit codes."}
              </p>
            </div>
            <span className="ws-chip" data-tone={status.authenticator ? "good" : "quiet"}>
              {status.authenticator ? "On" : "Off"}
            </span>
          </div>
          <div className="ws-actions">
            {status.authenticator ? (
              <>
                <button
                  type="button"
                  className="button"
                  disabled={busy}
                  onClick={() => {
                    setStep({ kind: "confirm", action: "codes" });
                    setCode("");
                  }}
                >
                  Get new recovery codes
                </button>
                <button
                  type="button"
                  className="ws-link"
                  disabled={busy}
                  onClick={() => {
                    setStep({ kind: "confirm", action: "off" });
                    setCode("");
                  }}
                >
                  Turn off
                </button>
              </>
            ) : (
              <button type="button" className="button" disabled={busy} onClick={() => void begin()}>
                {busy ? "Working..." : "Turn on two-step sign-in"}
              </button>
            )}
          </div>
        </div>
      ) : null}

      {status && step.kind === "status" ? <PasskeysSection authenticatorOn={status.authenticator} /> : null}

      {step.kind === "setup" ? (
        <form className="ws-form ws-security" onSubmit={confirm} noValidate>
          <h2>Add Connect Answer to your app</h2>
          <ol className="ws-steps">
            <li>Open your authenticator app and choose to add an account.</li>
            <li>Scan this code with the app.</li>
          </ol>
          <QrCode value={step.setup.uri} label="QR code for your authenticator app" />
          <p className="ws-muted">
            Can't scan? Type this key into the app instead: <code className="ws-key">{step.setup.key}</code>
          </p>
          <ol className="ws-steps" start={3}>
            <li>Type the 6-digit code the app shows.</li>
          </ol>
          <Field
            id="mfa-code"
            label="Code from your app"
            autoComplete="one-time-code"
            inputMode="numeric"
            value={code}
            onChange={(event) => setCode(event.target.value)}
          />
          <div className="ws-actions">
            <button type="submit" className="button" disabled={busy || !code.trim()}>
              {busy ? "Checking..." : "Turn on"}
            </button>
            <button type="button" className="ws-link" disabled={busy} onClick={() => setStep({ kind: "status" })}>
              Cancel
            </button>
          </div>
        </form>
      ) : null}

      {step.kind === "codes" ? (
        <div className="ws-security">
          <h2>Save your recovery codes</h2>
          <p>
            If you lose your phone, each of these codes signs you in once instead of a code from the
            app. Keep them somewhere safe, such as a password manager. You won't see them again.
          </p>
          <ul className="ws-codes" aria-label="Recovery codes">
            {step.codes.map((item) => (
              <li key={item}>
                <code>{item}</code>
              </li>
            ))}
          </ul>
          <div className="ws-actions">
            <button type="button" className="button" onClick={() => download(step.codes)}>
              Download as a text file
            </button>
            <button
              type="button"
              className="ws-link"
              onClick={() => {
                setStep({ kind: "status" });
                toast.success(
                  step.replaced
                    ? "Your new recovery codes are ready. The old ones no longer work."
                    : "Two-step sign-in is on.",
                );
              }}
            >
              I've saved them
            </button>
          </div>
        </div>
      ) : null}

      {step.kind === "confirm" ? (
        <form className="ws-form ws-security" onSubmit={(event) => act(event, step.action)} noValidate>
          <h2>{step.action === "off" ? "Turn off two-step sign-in" : "Get new recovery codes"}</h2>
          <p className="ws-muted">
            {step.action === "off"
              ? "Type a code from your app, or one of your recovery codes. Your recovery codes stop working too."
              : "Type a code from your app. Your old recovery codes stop working."}
          </p>
          <Field
            id="mfa-confirm-code"
            label={step.action === "off" ? "Code" : "Code from your app"}
            autoComplete="one-time-code"
            value={code}
            onChange={(event) => setCode(event.target.value)}
          />
          <div className="ws-actions">
            <button type="submit" className="button" disabled={busy || !code.trim()}>
              {busy ? "Checking..." : step.action === "off" ? "Turn off" : "Get new codes"}
            </button>
            <button type="button" className="ws-link" disabled={busy} onClick={() => setStep({ kind: "status" })}>
              Cancel
            </button>
          </div>
        </form>
      ) : null}
    </section>
  );
}

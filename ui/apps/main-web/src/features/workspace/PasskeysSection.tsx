import { createPasskey, passkeyCancelled, passkeysSupported } from "@connect/auth-core";
import { useToast } from "@connect/ui-web";
import { useEffect, useState } from "react";
import type { FormEvent } from "react";

import { messageOf } from "../../lib/api";
import { addPasskey, fetchPasskeys, passkeyCreationOptions, removePasskey, type PasskeyItem } from "./api";
import { Field } from "./fields";
import { Loading } from "./Loading";

function day(value: string): string {
  return new Date(value).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

/** A starting name, so a person with several passkeys can tell them apart. */
function suggestedName(): string {
  const agent = typeof navigator === "undefined" ? "" : navigator.userAgent;
  if (/iPhone|iPad/.test(agent)) return "iPhone or iPad";
  if (/Android/.test(agent)) return "Android phone";
  if (/Mac OS X/.test(agent)) return "Mac";
  if (/Windows/.test(agent)) return "Windows computer";
  return "";
}

/**
 * The person's passkeys (D40): sign in with a fingerprint, face or device PIN instead of a
 * password and a code. Adding one needs a code from the authenticator app when that is on.
 */
export function PasskeysSection({ authenticatorOn }: { authenticatorOn: boolean }) {
  const [items, setItems] = useState<PasskeyItem[] | null>(null);
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [code, setCode] = useState("");
  const [removing, setRemoving] = useState<PasskeyItem | null>(null);
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [supported] = useState(passkeysSupported);
  const toast = useToast();

  useEffect(() => {
    let current = true;
    setLoadError("");
    fetchPasskeys()
      .then((found) => {
        if (current) setItems(found.passkeys);
      })
      .catch((caught: unknown) => {
        if (current) setLoadError(messageOf(caught));
      });
    return () => {
      current = false;
    };
  }, [attempt]);

  const addKey = async (keyName: string, keyCode: string) => {
    setBusy(true);
    try {
      const { options } = await passkeyCreationOptions();
      const credential = await createPasskey(options);
      const added = await addPasskey({ name: keyName, credential, code: keyCode });
      setItems((list) => [...(list ?? []), added]);
      setAdding(false);
      setCode("");
      toast.success(`Passkey "${added.name}" added. Next time, choose "Sign in with a passkey".`);
    } catch (caught) {
      const why = passkeyCancelled(caught)
        ? "Your device was closed or the request was cancelled."
        : messageOf(caught);
      toast.error(`The passkey wasn't saved. ${why}`, {
        label: "Try again",
        run: () => void addKey(keyName, keyCode),
      });
    } finally {
      setBusy(false);
    }
  };

  const add = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void addKey(name.trim(), code.trim());
  };

  const remove = async (item: PasskeyItem) => {
    setBusy(true);
    try {
      await removePasskey(item.id);
      setItems((list) => (list ?? []).filter((other) => other.id !== item.id));
      setRemoving(null);
      toast.success(`Passkey "${item.name}" removed. It can't be used to sign in any more.`);
    } catch (caught) {
      toast.error(`Passkey "${item.name}" was not removed. ${messageOf(caught)}`, {
        label: "Try again",
        run: () => void remove(item),
      });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="ws-security" aria-labelledby="passkeys-title">
      <div className="ws-security-row">
        <div>
          <h2 id="passkeys-title">Passkeys</h2>
          <p className="ws-muted">
            Sign in with your fingerprint, face or device PIN instead of a password and code. A passkey
            only works on Connect Answer, so it can't be phished.
          </p>
        </div>
        <span className="ws-chip" data-tone={items && items.length > 0 ? "good" : "quiet"}>
          {items && items.length > 0 ? `${items.length} added` : "None"}
        </span>
      </div>

      {items === null ? (
        <Loading what="Your passkeys" error={loadError} onRetry={() => setAttempt((count) => count + 1)} />
      ) : null}

      {items && items.length > 0 ? (
        <ul className="ws-passkeys" aria-label="Your passkeys">
          {items.map((item) => (
            <li key={item.id}>
              <div>
                <strong>{item.name}</strong>
                <span className="ws-muted">
                  {item.synced ? "Synced with your account" : "On one device"} · Added {day(item.created_at)}
                  {item.last_used_at ? ` · Last used ${day(item.last_used_at)}` : " · Not used yet"}
                </span>
              </div>
              {removing?.id === item.id ? (
                <div className="ws-actions">
                  <button type="button" className="button" disabled={busy} onClick={() => void remove(item)}>
                    {busy ? "Removing..." : "Remove"}
                  </button>
                  <button type="button" className="ws-link" disabled={busy} onClick={() => setRemoving(null)}>
                    Keep it
                  </button>
                </div>
              ) : (
                <button
                  type="button"
                  className="ws-link"
                  disabled={busy}
                  aria-label={`Remove ${item.name}`}
                  onClick={() => setRemoving(item)}
                >
                  Remove
                </button>
              )}
            </li>
          ))}
        </ul>
      ) : null}

      {!supported ? (
        <p className="ws-muted">This browser can't make passkeys. Try a current version of Chrome, Edge, Safari or Firefox.</p>
      ) : adding ? (
        <form className="ws-form" onSubmit={add} noValidate>
          <Field
            id="passkey-name"
            label="Name"
            hint="So you can tell your passkeys apart, for example Work laptop."
            maxLength={60}
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
          {authenticatorOn ? (
            <Field
              id="passkey-code"
              label="Code from your authenticator app"
              autoComplete="one-time-code"
              inputMode="numeric"
              value={code}
              onChange={(event) => setCode(event.target.value)}
            />
          ) : null}
          <div className="ws-actions">
            <button type="submit" className="button" disabled={busy || (authenticatorOn && !code.trim())}>
              {busy ? "Waiting for your device..." : "Continue"}
            </button>
            <button type="button" className="ws-link" disabled={busy} onClick={() => setAdding(false)}>
              Cancel
            </button>
          </div>
        </form>
      ) : items !== null ? (
        <div className="ws-actions">
          <button
            type="button"
            className="button"
            disabled={busy}
            onClick={() => {
              setAdding(true);
              setName(suggestedName());
              setCode("");
            }}
          >
            Add a passkey
          </button>
        </div>
      ) : null}
    </div>
  );
}

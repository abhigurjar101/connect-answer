import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";

import {
  CONTACT_FALLBACK,
  fetchVoiceCallConsent,
  requestVoiceCall,
} from "../../concierge/api";
import type { VoiceCallConsent } from "../../concierge/api";
import { isStaticPreview } from "../../concierge/store";
import { Reveal, SectionHeading } from "./primitives";

type Status =
  | { kind: "idle" | "sending" | "placed" }
  | { kind: "error"; text: string };

type ConsentState =
  | { kind: "loading" }
  | { kind: "ready"; consent: VoiceCallConsent }
  | { kind: "unavailable" };

const digitCount = (value: string) => value.replace(/\D/g, "").length;

/** Hear the assistant for yourself: enter a number and it calls you. */
export function CallMe() {
  const [consent, setConsent] = useState<ConsentState>(
    isStaticPreview() ? { kind: "unavailable" } : { kind: "loading" },
  );
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const [agreed, setAgreed] = useState(false);
  const [errors, setErrors] = useState<{ phone?: string; agreed?: string }>({});
  const [status, setStatus] = useState<Status>({ kind: "idle" });
  const formRef = useRef<HTMLFormElement>(null);

  useEffect(() => {
    if (isStaticPreview()) return;
    const controller = new AbortController();
    fetchVoiceCallConsent(controller.signal)
      .then((loaded) => setConsent({ kind: "ready", consent: loaded }))
      .catch((error: unknown) => {
        if (!(error instanceof DOMException && error.name === "AbortError")) {
          setConsent({ kind: "unavailable" });
        }
      });
    return () => controller.abort();
  }, []);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (consent.kind !== "ready") return;
    const found: { phone?: string; agreed?: string } = {};
    const digits = digitCount(phone);
    if (digits < 10 || digits > 11) found.phone = "Enter a 10-digit US phone number.";
    if (!agreed) found.agreed = "Please tick the box to confirm you agree to the call.";
    setErrors(found);
    if (found.phone || found.agreed) {
      requestAnimationFrame(() =>
        formRef.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus(),
      );
      return;
    }
    setStatus({ kind: "sending" });
    try {
      const data = new FormData(event.currentTarget);
      await requestVoiceCall({
        name: name.trim(),
        phone: phone.trim(),
        consent: agreed,
        consent_version: consent.consent.version,
        website: String(data.get("website") ?? ""),
      });
      setPhone("");
      setName("");
      setAgreed(false);
      setStatus({ kind: "placed" });
    } catch (error) {
      setStatus({
        kind: "error",
        text:
          error instanceof Error && error.name !== "TypeError"
            ? error.message
            : `We couldn't place the call. You can reach the team at ${CONTACT_FALLBACK.email} or ${CONTACT_FALLBACK.phone}.`,
      });
    }
  };

  const unavailable = consent.kind === "unavailable";

  return (
    <section className="section section-night call-me" id="call-me">
      <div className="wrap call-me-grid">
        <Reveal>
          <SectionHeading
            eyebrow="Hear it for yourself"
            lede="Enter your number and our AI assistant rings you within seconds. Ask it what Connect Answer does and how it could help your business."
          >
            Have our AI assistant <em>call you.</em>
          </SectionHeading>
          <p className="fine-print call-me-note">
            It's an AI and says so at the start. Please don&apos;t share patient information on the
            call.
          </p>
        </Reveal>

        <form
          className="call-me-form"
          ref={formRef}
          onSubmit={submit}
          noValidate
          aria-label="Have the Connect Answer AI assistant call you"
        >
          <div className="call-me-field">
            <label htmlFor="call-me-name">First name (optional)</label>
            <input
              id="call-me-name"
              name="name"
              type="text"
              autoComplete="given-name"
              maxLength={60}
              value={name}
              disabled={unavailable}
              onChange={(event) => setName(event.target.value)}
            />
          </div>

          <div className="call-me-field" data-invalid={errors.phone ? "true" : undefined}>
            <label htmlFor="call-me-phone">Your phone number</label>
            <input
              id="call-me-phone"
              name="phone"
              type="tel"
              inputMode="tel"
              autoComplete="tel-national"
              placeholder="(555) 123-4567"
              maxLength={20}
              value={phone}
              disabled={unavailable}
              aria-invalid={errors.phone ? true : undefined}
              aria-describedby={errors.phone ? "call-me-phone-error" : undefined}
              onChange={(event) => {
                setPhone(event.target.value);
                setErrors((current) => ({ ...current, phone: undefined }));
              }}
            />
            {errors.phone ? (
              <p className="call-me-error" id="call-me-phone-error">
                {errors.phone}
              </p>
            ) : null}
          </div>

          <label className="contact-trap" aria-hidden="true">
            Website
            <input name="website" type="text" tabIndex={-1} autoComplete="off" />
          </label>

          <div className="call-me-consent" data-invalid={errors.agreed ? "true" : undefined}>
            <input
              id="call-me-consent"
              type="checkbox"
              checked={agreed}
              disabled={consent.kind !== "ready"}
              aria-invalid={errors.agreed ? true : undefined}
              aria-describedby={errors.agreed ? "call-me-consent-error" : undefined}
              onChange={(event) => {
                setAgreed(event.target.checked);
                setErrors((current) => ({ ...current, agreed: undefined }));
              }}
            />
            <label htmlFor="call-me-consent">
              {consent.kind === "ready"
                ? consent.consent.text
                : consent.kind === "loading"
                  ? "Loading..."
                  : "The call form isn't available right now."}
            </label>
          </div>
          {errors.agreed ? (
            <p className="call-me-error" id="call-me-consent-error">
              {errors.agreed}
            </p>
          ) : null}

          <button
            type="submit"
            className="button button-bright button-lg"
            disabled={status.kind === "sending" || consent.kind !== "ready"}
          >
            {status.kind === "sending" ? "Calling..." : "Call me now"}
          </button>

          <p className="call-me-status" role="status">
            {status.kind === "placed"
              ? "Calling you now. Your phone should ring in a few seconds. If you miss it, please wait a few minutes before asking again."
              : null}
            {status.kind === "error" ? status.text : null}
            {unavailable && status.kind === "idle"
              ? `Calls aren't available here right now. You can reach the team at ${CONTACT_FALLBACK.email} or ${CONTACT_FALLBACK.phone}.`
              : null}
          </p>
        </form>
      </div>
    </section>
  );
}

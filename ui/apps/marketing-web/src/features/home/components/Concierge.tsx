import { useState } from "react";
import type { FormEvent } from "react";

import { CONTACT_FALLBACK, submitLead } from "../../concierge/api";
import { isStaticPreview } from "../../concierge/preview";

type FormState = { kind: "idle" | "sending" | "sent" } | { kind: "error" | "preview"; text: string };

export function ContactForm() {
  const [state, setState] = useState<FormState>({ kind: "idle" });

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const field = (name: string) => String(data.get(name) ?? "").trim();

    if (isStaticPreview()) {
      setState({
        kind: "preview",
        text: `This is a shared preview, so nothing was sent. Email ${CONTACT_FALLBACK.email} or call ${CONTACT_FALLBACK.phone}.`,
      });
      return;
    }

    setState({ kind: "sending" });
    try {
      await submitLead({
        name: field("name"),
        email: field("email"),
        company: field("company"),
        message: field("message"),
        website: field("website"),
      });
      form.reset();
      setState({ kind: "sent" });
    } catch (error) {
      setState({
        kind: "error",
        text:
          error instanceof Error && error.name !== "TypeError"
            ? error.message
            : `That didn't send. Email ${CONTACT_FALLBACK.email} or call ${CONTACT_FALLBACK.phone}.`,
      });
    }
  };

  return (
    <form className="contact-form" onSubmit={submit} aria-label="Contact the Connect Answer team">
      <h3>Leave your details</h3>
      <label className="field">
        <span>Name</span>
        <input name="name" type="text" required maxLength={120} autoComplete="name" />
      </label>
      <label className="field">
        <span>Work email</span>
        <input name="email" type="email" required maxLength={160} autoComplete="email" />
      </label>
      <label className="field">
        <span>Company</span>
        <input name="company" type="text" maxLength={160} autoComplete="organization" />
      </label>
      <label className="field">
        <span>How can we help?</span>
        <textarea name="message" rows={3} maxLength={2000} />
      </label>
      <label className="contact-trap" aria-hidden="true">
        Website
        <input name="website" type="text" tabIndex={-1} autoComplete="off" />
      </label>
      <p className="contact-privacy">Please don&apos;t include patient information.</p>
      <button type="submit" className="button button-night" disabled={state.kind === "sending"}>
        {state.kind === "sending" ? "Sending..." : "Send to the team"}
      </button>
      <p className="contact-status" role="status">
        {state.kind === "sent" ? "Thanks. The team has your details and will follow up." : null}
        {state.kind === "error" || state.kind === "preview" ? state.text : null}
      </p>
    </form>
  );
}

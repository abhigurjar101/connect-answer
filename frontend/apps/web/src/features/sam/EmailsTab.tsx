import { useCallback, useEffect, useState } from "react";

import { messageOf } from "../auth/api";
import { Field } from "../workspace/fields";
import { useWorkspace } from "../workspace/WorkspaceContext";
import {
  addEmail,
  deleteEmail,
  draftEmail,
  fetchEmails,
  makeDefaultEmail,
  previewEmail,
  saveSamSettings,
  updateEmail,
  type EmailPreview,
  type SamOverview,
  type SavedEmails,
} from "./api";
import { FollowUps } from "./FollowUps";
import { Notice, Problem } from "./parts";

const fieldHelp: Record<string, string> = {
  firstName: "first name",
  lastName: "last name",
  company: "company",
  title: "job title",
  city: "city",
  industry: "industry",
  senderName: "your name",
  businessName: "your business",
  bookingLink: "booking link",
};

function SignatureCard({
  sam,
  onSaved,
}: {
  sam: SamOverview;
  onSaved: (next: SamOverview) => void;
}) {
  const { tenant } = useWorkspace();
  const settings = sam.settings;
  const [signature, setSignature] = useState(settings?.signature ?? "");
  const [booking, setBooking] = useState(settings?.booking_url ?? "");
  const [append, setAppend] = useState(settings?.append_booking ?? true);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  if (!settings) return null;
  const changed =
    signature !== settings.signature ||
    booking !== settings.booking_url ||
    append !== settings.append_booking;

  const save = async () => {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      onSaved(
        await saveSamSettings(tenant.id, {
          ...settings,
          signature,
          booking_url: booking,
          append_booking: append,
        }),
      );
      setMessage("Saved. Every email now ends with this.");
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="ad-card ad-card-pad sam-card" aria-labelledby="sig-title">
      <h2 id="sig-title">Signature and booking link</h2>
      <div className="ws-field">
        <label htmlFor="sig-text">Signature</label>
        <textarea
          id="sig-text"
          rows={4}
          maxLength={600}
          placeholder={"Pat Lee\nSales, Acme Dental Supply\n(410) 555-0100"}
          value={signature}
          disabled={!sam.can_manage}
          onChange={(event) => setSignature(event.target.value)}
        />
        <p className="ws-hint">Added under every email, above your address and the unsubscribe line.</p>
      </div>
      <Field
        id="sig-booking"
        label="Booking link (Calendly, Microsoft Bookings, HubSpot...)"
        type="url"
        placeholder="https://calendly.com/your-name/intro"
        value={booking}
        disabled={!sam.can_manage}
        onChange={(event) => setBooking(event.target.value)}
      />
      <label className="sam-switch">
        <input
          type="checkbox"
          checked={append}
          disabled={!sam.can_manage}
          onChange={(event) => setAppend(event.target.checked)}
        />
        <span>
          <strong>Add &quot;Pick a time that suits you&quot; with the link to every email</strong>
          <span className="ws-muted">
            {" "}
            Or place it yourself with {"{{bookingLink}}"}. A click on it makes the lead hot.
          </span>
        </span>
      </label>
      {message ? <Notice>{message}</Notice> : null}
      <Problem text={error} />
      {sam.can_manage ? (
        <button type="button" className="button" disabled={busy || !changed} onClick={() => void save()}>
          {busy ? "Saving..." : "Save"}
        </button>
      ) : null}
    </section>
  );
}

export function EmailsTab({
  sam,
  onChanged,
  onSaved,
}: {
  sam: SamOverview;
  onChanged: () => void;
  onSaved: (next: SamOverview) => void;
}) {
  const { tenant } = useWorkspace();
  const [emails, setEmails] = useState<SavedEmails | null>(null);
  // The email open in the editor: an id, "new", or "" for the first one.
  const [openId, setOpenId] = useState("");
  const [name, setName] = useState("");
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [goal, setGoal] = useState("");
  const [left, setLeft] = useState<number | null>(null);
  const [preview, setPreview] = useState<EmailPreview | null>(null);
  const [busy, setBusy] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  const open = useCallback(
    (found: SavedEmails, id: string) => {
      const item = found.items.find((email) => email.id === id) ?? found.items[0];
      if (id === "new" || !item) {
        setOpenId("new");
        setName(found.items.length === 0 ? "Main email" : `Email ${found.items.length + 1}`);
        setSubject("");
        setBody("");
        setPreview(null);
        return;
      }
      setOpenId(item.id);
      setName(item.name);
      setSubject(item.subject);
      setBody(item.body);
      previewEmail(tenant.id, item.id)
        .then(setPreview)
        .catch(() => setPreview(null));
    },
    [tenant.id],
  );

  const load = useCallback(
    async (show: string) => {
      try {
        const found = await fetchEmails(tenant.id);
        setEmails(found);
        open(found, show);
      } catch (caught) {
        setError(messageOf(caught));
      }
    },
    [tenant.id, open],
  );

  useEffect(() => {
    void load("");
  }, [load]);

  const act = async (label: string, work: () => Promise<{ text: string; show: string }>) => {
    setBusy(label);
    setError("");
    setMessage("");
    try {
      const done = await work();
      setMessage(done.text);
      await load(done.show);
      onChanged();
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy("");
    }
  };

  const draft = async () => {
    setBusy("draft");
    setError("");
    setMessage("");
    try {
      const written = await draftEmail(tenant.id, goal);
      setSubject(written.subject);
      setBody(written.body);
      setLeft(written.left);
      setMessage("Sam wrote a draft. Read it, change what you like, then save.");
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy("");
    }
  };

  if (!emails) return <Problem text={error} />;
  const current = emails.items.find((email) => email.id === openId);
  const words = body.trim() ? body.trim().split(/\s+/).length : 0;
  const tooLong = words > emails.max_words || body.length > emails.max_chars;
  const isNew = openId === "new";
  const changed = isNew || !current || name !== current.name || subject !== current.subject || body !== current.body;
  const room = emails.items.length < emails.max_templates;

  return (
    <>
      {message ? <Notice>{message}</Notice> : null}
      <Problem text={error} />
      <div className="sam-emails">
        <nav className="ad-card ad-card-pad sam-groups" aria-label="Your emails">
          <h2>
            Your emails{" "}
            <span className="ws-muted">
              {emails.items.length} of {emails.max_templates}
            </span>
          </h2>
          <ul>
            {emails.items.map((email) => (
              <li key={email.id}>
                <button
                  type="button"
                  aria-pressed={openId === email.id}
                  onClick={() => open(emails, email.id)}
                >
                  <span>{email.name}</span>
                  {email.is_default ? (
                    <span className="ws-chip" data-tone="good">
                      Default
                    </span>
                  ) : null}
                </button>
              </li>
            ))}
            {isNew ? (
              <li>
                <button type="button" aria-pressed>
                  <span>{name || "New email"}</span>
                </button>
              </li>
            ) : null}
          </ul>
          {room && !isNew ? (
            <button type="button" className="button button-secondary" onClick={() => open(emails, "new")}>
              New email
            </button>
          ) : null}
          <p className="ws-hint">
            The default goes to every lead. Give a group its own email in Leads, or pick one for a
            single lead with Edit.
          </p>
        </nav>

        <div className="sam-two">
          <section className="ad-card ad-card-pad sam-card" aria-labelledby="editor-title">
            <h2 id="editor-title">{isNew ? "New email" : "Edit email"}</h2>
            <div className="sam-draft">
              <div className="ws-field">
                <label htmlFor="em-goal">What is this email for? (optional)</label>
                <input
                  id="em-goal"
                  maxLength={300}
                  placeholder="Offer a short call about next-day delivery"
                  value={goal}
                  onChange={(event) => setGoal(event.target.value)}
                />
              </div>
              <button
                type="button"
                className="button button-secondary"
                disabled={busy !== ""}
                onClick={() => void draft()}
              >
                {busy === "draft" ? "Writing..." : "Draft with AI"}
              </button>
              <p className="ws-hint">
                {left !== null
                  ? `${left} AI drafts left this month.`
                  : "Sam writes from what you taught it on the Brain tab."}
              </p>
            </div>
            <Field id="em-name" label="Name (only you see it)" value={name} maxLength={60} onChange={(event) => setName(event.target.value)} />
            <Field
              id="em-subject"
              label="Subject"
              maxLength={emails.max_subject}
              value={subject}
              onChange={(event) => setSubject(event.target.value)}
            />
            <div className="ws-field">
              <label htmlFor="em-body">Message</label>
              <textarea id="em-body" rows={12} value={body} onChange={(event) => setBody(event.target.value)} />
              <p className="ws-hint" data-over={tooLong ? "true" : undefined}>
                {words} of {emails.max_words} words · {body.length} of {emails.max_chars} characters
              </p>
            </div>
            <div>
              <p className="ws-hint">
                Tap to add a blank Sam fills in for each person. If a lead might not have it, add a
                word to use instead, like {"{{firstName|there}}"}.
              </p>
              <div className="sam-fields">
                {emails.merge_fields.map((field) => (
                  <button
                    key={field}
                    type="button"
                    className="ws-filter"
                    title={fieldHelp[field]}
                    onClick={() =>
                      setBody((text) => `${text}{{${field}${field === "firstName" ? "|there" : ""}}}`)
                    }
                  >
                    {`{{${field}}}`}
                  </button>
                ))}
              </div>
            </div>
            <div className="ws-actions">
              <button
                type="button"
                className="button"
                disabled={busy !== "" || !changed || tooLong || !subject.trim() || !body.trim() || !name.trim()}
                onClick={() =>
                  void act("save", async () => {
                    if (isNew) {
                      const made = await addEmail(tenant.id, { name, subject, body });
                      return { text: `${made.name} saved.`, show: made.id };
                    }
                    await updateEmail(tenant.id, openId, { name, subject, body });
                    return { text: "Saved.", show: openId };
                  })
                }
              >
                {busy === "save" ? "Saving..." : "Save email"}
              </button>
              {current && !current.is_default ? (
                <button
                  type="button"
                  className="button button-secondary"
                  disabled={busy !== ""}
                  onClick={() =>
                    void act("default", async () => {
                      await makeDefaultEmail(tenant.id, current.id);
                      return { text: `${current.name} is now the default.`, show: current.id };
                    })
                  }
                >
                  Make default
                </button>
              ) : null}
              {current && !current.is_default ? (
                <button
                  type="button"
                  className="ws-link"
                  disabled={busy !== ""}
                  onClick={() => {
                    if (!window.confirm(`Remove ${current.name}? Leads and groups using it get the default.`)) return;
                    void act("delete", async () => {
                      await deleteEmail(tenant.id, current.id);
                      return { text: "Removed.", show: "" };
                    });
                  }}
                >
                  Remove
                </button>
              ) : null}
              {isNew && emails.items.length > 0 ? (
                <button type="button" className="ws-link" onClick={() => open(emails, "")}>
                  Cancel
                </button>
              ) : null}
            </div>
          </section>

          <section className="ad-card ad-card-pad sam-card" aria-labelledby="look-title">
            <h2 id="look-title">How it will look</h2>
            {preview && !isNew ? (
              <>
                <p className="sam-preview-subject">{preview.subject}</p>
                <p className="sam-preview-body">{preview.body}</p>
                {preview.missing.length > 0 ? (
                  <Notice>
                    This lead has no {preview.missing.map((field) => `{{${field}}}`).join(", ")}. Sam
                    leaves out leads like this unless the blank has a fallback.
                  </Notice>
                ) : null}
              </>
            ) : (
              <p className="ws-muted">Save the email and add a lead to see it with their details.</p>
            )}
          </section>
        </div>
      </div>

      <SignatureCard key={sam.settings?.signature ?? ""} sam={sam} onSaved={onSaved} />
      {emails.items.length > 0 ? (
        <FollowUps gapDays={sam.settings?.follow_up_gap_days ?? 3} canManage={sam.can_manage} />
      ) : null}
    </>
  );
}

import { useCallback, useEffect, useRef, useState } from "react";

import { messageOf } from "../../lib/api";
import { Field, useToast } from "@connect/ui-web";
import { useWorkspace } from "../../app/WorkspaceContext";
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
  type SavedEmail,
  type SavedEmails,
} from "./api";
import { FollowUps } from "./FollowUps";
import { Notice, Problem, when } from "./parts";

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

function wordCount(text: string): number {
  return text.trim() ? text.trim().split(/\s+/).length : 0;
}

/** A web address as typed ("www.acme.com" or "acme.com/offer"), made whole, or null. */
export function cleanLink(typed: string): string | null {
  const text = typed.trim();
  if (!text || /\s/.test(text)) return null;
  const whole = /^https?:\/\//i.test(text) ? text : `https://${text}`;
  try {
    const url = new URL(whole);
    return url.hostname.includes(".") ? whole : null;
  } catch {
    return null;
  }
}

function SignatureCard({
  sam,
  onSaved,
}: {
  sam: SamOverview;
  onSaved: (next: SamOverview) => void;
}) {
  const { tenant } = useWorkspace();
  const toast = useToast();
  const settings = sam.settings;
  const [signature, setSignature] = useState(settings?.signature ?? "");
  const [booking, setBooking] = useState(settings?.booking_url ?? "");
  const [append, setAppend] = useState(settings?.append_booking ?? true);
  const [busy, setBusy] = useState(false);
  if (!settings) return null;
  const changed =
    signature !== settings.signature ||
    booking !== settings.booking_url ||
    append !== settings.append_booking;

  const save = async () => {
    setBusy(true);
    try {
      onSaved(
        await saveSamSettings(tenant.id, {
          ...settings,
          signature,
          booking_url: booking,
          append_booking: append,
        }),
      );
      toast.success("Signature saved. Every email now ends with it.");
    } catch (caught) {
      toast.error(`Signature not saved. ${messageOf(caught)}`, { label: "Try again", run: () => void save() });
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
      {sam.can_manage ? (
        <button type="button" className="button" disabled={busy || !changed} onClick={() => void save()}>
          {busy ? "Saving..." : "Save"}
        </button>
      ) : null}
    </section>
  );
}

/** Every saved email in one table; a row opens it in the editor. */
function EmailList({
  emails,
  busy,
  onOpen,
  onNew,
  onMakeDefault,
}: {
  emails: SavedEmails;
  busy: string;
  onOpen: (id: string) => void;
  onNew: () => void;
  onMakeDefault: (email: SavedEmail) => void;
}) {
  const room = emails.items.length < emails.max_templates;
  return (
    <section className="ad-card ad-card-pad sam-card" aria-labelledby="list-title">
      <div className="sam-list-head">
        <h2 id="list-title">
          Saved emails{" "}
          <span className="ws-muted">
            {emails.items.length} of {emails.max_templates}
          </span>
        </h2>
        {room ? (
          <button type="button" className="button" onClick={onNew}>
            New email
          </button>
        ) : null}
      </div>
      {emails.items.length === 0 ? (
        <div className="sam-empty">
          <p>No saved emails yet. Write the first one Sam sends to your leads.</p>
        </div>
      ) : (
        <div className="ws-table-wrap">
          <table className="ws-table sam-email-table">
            <thead>
              <tr>
                <th scope="col">Name</th>
                <th scope="col">Subject</th>
                <th scope="col">Length</th>
                <th scope="col">Last saved</th>
                <th scope="col">
                  <span className="visually-hidden">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {emails.items.map((email) => (
                <tr key={email.id}>
                  <td data-label="Name">
                    <button type="button" className="ws-link sam-email-name" onClick={() => onOpen(email.id)}>
                      {email.name}
                    </button>
                    {email.is_default ? (
                      <span className="ws-chip" data-tone="good">
                        Default
                      </span>
                    ) : null}
                  </td>
                  <td data-label="Subject" className="sam-email-subject">
                    {email.subject}
                  </td>
                  <td data-label="Length">{wordCount(email.body)} words</td>
                  <td data-label="Last saved">{when(email.updated_at)}</td>
                  <td className="sam-email-actions">
                    <button
                      type="button"
                      className="ws-link"
                      aria-label={`Edit ${email.name}`}
                      onClick={() => onOpen(email.id)}
                    >
                      Edit
                    </button>
                    {!email.is_default ? (
                      <button
                        type="button"
                        className="ws-link"
                        disabled={busy !== ""}
                        aria-label={`Make ${email.name} the default`}
                        onClick={() => onMakeDefault(email)}
                      >
                        Make default
                      </button>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="ws-hint">
        The default goes to every lead. Give a group its own email in Leads, or pick one for a single lead
        with Edit.
      </p>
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
  const toast = useToast();
  const [emails, setEmails] = useState<SavedEmails | null>(null);
  // The list of saved emails, or the editor on one of them ("new" for a new one).
  const [openId, setOpenId] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [goal, setGoal] = useState("");
  const [left, setLeft] = useState<number | null>(null);
  const [preview, setPreview] = useState<EmailPreview | null>(null);
  const [busy, setBusy] = useState("");
  const [message, setMessage] = useState("");
  const [loadError, setLoadError] = useState("");
  const [link, setLink] = useState("");
  // Where the cursor last was in the message, so a blank or link goes there even after
  // the person clicks somewhere else to add it. Null puts it at the end.
  const caret = useRef<number | null>(null);

  /** Put text where the cursor was in the message, or at the end. */
  const insert = (text: string) => {
    const start = Math.min(caret.current ?? body.length, body.length);
    const before = body.slice(0, start);
    const gap = before && !/\s$/.test(before) && /^https?:/.test(text) ? " " : "";
    setBody(`${before}${gap}${text}${body.slice(start)}`);
    caret.current = start + gap.length + text.length;
  };

  const open = useCallback(
    (found: SavedEmails, id: string) => {
      const item = found.items.find((email) => email.id === id);
      setMessage("");
      if (id === "new" || !item) {
        caret.current = null;
        setOpenId("new");
        setName(found.items.length === 0 ? "Main email" : `Email ${found.items.length + 1}`);
        setSubject("");
        setBody("");
        setGoal("");
        setPreview(null);
        return;
      }
      caret.current = null;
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

  const load = useCallback(async () => {
    const found = await fetchEmails(tenant.id);
    setEmails(found);
    return found;
  }, [tenant.id]);

  useEffect(() => {
    load()
      .then(() => setLoadError(""))
      .catch((caught: unknown) => setLoadError(messageOf(caught)));
  }, [load]);


  if (!emails) {
    return loadError ? (
      <div className="ad-card ad-card-pad sam-card">
        <Problem text={`Your saved emails didn't load. ${loadError}`} />
        <button
          type="button"
          className="button button-secondary"
          onClick={() => {
            setLoadError("");
            load().catch((caught: unknown) => setLoadError(messageOf(caught)));
          }}
        >
          Try again
        </button>
      </div>
    ) : (
      <p role="status">Loading...</p>
    );
  }

  const makeDefault = async (email: SavedEmail) => {
    setBusy("default");
    try {
      await makeDefaultEmail(tenant.id, email.id);
      await load();
      onChanged();
      toast.success(`"${email.name}" is now the default email.`);
    } catch (caught) {
      toast.error(`"${email.name}" was not made the default. ${messageOf(caught)}`, {
        label: "Try again",
        run: () => void makeDefault(email),
      });
    } finally {
      setBusy("");
    }
  };

  if (openId === null) {
    return (
      <>
        <EmailList
          emails={emails}
          busy={busy}
          onOpen={(id) => open(emails, id)}
          onNew={() => open(emails, "new")}
          onMakeDefault={(email) => void makeDefault(email)}
        />
        <SignatureCard key={sam.settings?.signature ?? ""} sam={sam} onSaved={onSaved} />
        {emails.items.length > 0 ? (
          <FollowUps gapDays={sam.settings?.follow_up_gap_days ?? 3} canManage={sam.can_manage} />
        ) : null}
      </>
    );
  }

  const current = emails.items.find((email) => email.id === openId);
  const words = wordCount(body);
  const tooLong = words > emails.max_words || body.length > emails.max_chars;
  const isNew = openId === "new";
  const changed = isNew || !current || name !== current.name || subject !== current.subject || body !== current.body;
  const label = name.trim() || "This email";

  const save = async () => {
    setBusy("save");
    try {
      if (isNew) {
        await addEmail(tenant.id, { name, subject, body });
      } else {
        await updateEmail(tenant.id, openId, { name, subject, body });
      }
      await load();
      onChanged();
      toast.success(`"${label}" saved.`);
      // Back to the list at the top of the tab, where the saved email now shows.
      setOpenId(null);
      window.scrollTo({ top: 0 });
    } catch (caught) {
      // The editor keeps everything typed, so nothing is lost.
      toast.error(`"${label}" was not saved. ${messageOf(caught)}`, { label: "Try again", run: () => void save() });
    } finally {
      setBusy("");
    }
  };

  const remove = async () => {
    if (!current) return;
    if (!window.confirm(`Remove ${current.name}? Leads and groups using it get the default.`)) return;
    setBusy("delete");
    try {
      await deleteEmail(tenant.id, current.id);
      await load();
      onChanged();
      toast.success(`"${current.name}" removed.`);
      setOpenId(null);
    } catch (caught) {
      toast.error(`"${current.name}" was not removed. ${messageOf(caught)}`);
    } finally {
      setBusy("");
    }
  };

  const draft = async () => {
    setBusy("draft");
    setMessage("");
    try {
      const written = await draftEmail(tenant.id, goal);
      setSubject(written.subject);
      setBody(written.body);
      setLeft(written.left);
      setMessage("Sam wrote a draft. Read it, change what you like, then save.");
    } catch (caught) {
      toast.error(`Sam couldn't write a draft. ${messageOf(caught)}`);
    } finally {
      setBusy("");
    }
  };

  const leave = () => {
    if (changed && !isNew && !window.confirm("Leave without saving your changes?")) return;
    setOpenId(null);
  };

  return (
    <>
      <p className="sam-back">
        <button type="button" className="ws-link" onClick={leave}>
          ← All saved emails
        </button>
      </p>
      {message ? <Notice>{message}</Notice> : null}
      <div className="sam-two">
        <section className="ad-card ad-card-pad sam-card" aria-labelledby="editor-title">
          <h2 id="editor-title">
            {isNew ? "New email" : `Edit ${current?.name ?? "email"}`}
            {current?.is_default ? (
              <span className="ws-chip" data-tone="good">
                Default
              </span>
            ) : null}
          </h2>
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
            <button type="button" className="button button-secondary" disabled={busy !== ""} onClick={() => void draft()}>
              {busy === "draft" ? "Writing..." : "Draft with AI"}
            </button>
            <p className="ws-hint">
              {left !== null ? `${left} AI drafts left this month.` : "Sam writes from what you taught it on the Brain tab."}
            </p>
          </div>
          <Field
            id="em-name"
            label="Name (only you see it)"
            value={name}
            maxLength={60}
            onChange={(event) => setName(event.target.value)}
          />
          <Field
            id="em-subject"
            label="Subject"
            maxLength={emails.max_subject}
            value={subject}
            onChange={(event) => setSubject(event.target.value)}
          />
          <div className="ws-field">
            <label htmlFor="em-body">Message</label>
            <textarea
              id="em-body"
              rows={12}
              value={body}
              onChange={(event) => setBody(event.target.value)}
              onSelect={(event) => {
                caret.current = event.currentTarget.selectionStart;
              }}
            />
            <p className="ws-hint" data-over={tooLong ? "true" : undefined}>
              {words} of {emails.max_words} words · {body.length} of {emails.max_chars} characters
            </p>
          </div>
          <div>
            <p className="ws-hint">
              Tap to add a blank Sam fills in for each person. If a lead might not have it, add a word to use
              instead, like {"{{firstName|there}}"}.
            </p>
            <div className="sam-fields">
              {emails.merge_fields.map((field) => (
                <button
                  key={field}
                  type="button"
                  className="ws-filter"
                  title={fieldHelp[field]}
                  onClick={() => insert(`{{${field}${field === "firstName" ? "|there" : ""}}}`)}
                >
                  {`{{${field}}}`}
                </button>
              ))}
            </div>
          </div>
          <div className="ws-field">
            <label htmlFor="em-link">Add a link (your website, a product page, an offer)</label>
            <form
              className="ws-search"
              onSubmit={(event) => {
                event.preventDefault();
                const whole = cleanLink(link);
                if (!whole) {
                  toast.error(`"${link.trim() || "That"}" is not a web address. Type one like www.yourbusiness.com.`);
                  return;
                }
                insert(whole);
                setLink("");
                toast.success("Link added to the message. Save the email to keep it.");
              }}
            >
              <input
                id="em-link"
                placeholder="www.yourbusiness.com"
                value={link}
                onChange={(event) => setLink(event.target.value)}
              />
              <button type="submit" className="button button-secondary" disabled={!link.trim()}>
                Add link
              </button>
            </form>
            <p className="ws-hint">
              Goes where your cursor was in the message. Sam counts each click on the Reports tab. Your booking link
              is set below the email list, and a click on it makes the lead hot.
            </p>
          </div>
          <div className="ws-actions">
            <button
              type="button"
              className="button"
              disabled={busy !== "" || !changed || tooLong || !subject.trim() || !body.trim() || !name.trim()}
              onClick={() => void save()}
            >
              {busy === "save" ? "Saving..." : "Save email"}
            </button>
            {current && !current.is_default ? (
              <button
                type="button"
                className="button button-secondary"
                disabled={busy !== ""}
                onClick={() => void makeDefault(current)}
              >
                Make default
              </button>
            ) : null}
            {current && !current.is_default ? (
              <button type="button" className="ws-link" disabled={busy !== ""} onClick={() => void remove()}>
                Remove
              </button>
            ) : null}
            <button type="button" className="ws-link" disabled={busy === "save"} onClick={leave}>
              Cancel
            </button>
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
                  This lead has no {preview.missing.map((field) => `{{${field}}}`).join(", ")}. Sam leaves out
                  leads like this unless the blank has a fallback.
                </Notice>
              ) : null}
            </>
          ) : (
            <p className="ws-muted">Save the email and add a lead to see it with their details.</p>
          )}
        </section>
      </div>
    </>
  );
}

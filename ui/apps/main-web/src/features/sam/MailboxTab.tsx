import { useEffect, useState, type FormEvent } from "react";

import { messageOf } from "../../lib/api";
import { Field, useToast } from "@connect/ui-web";
import { useWorkspace } from "../../app/WorkspaceContext";
import {
  checkSharedMailbox,
  connectMailbox,
  connectMicrosoft,
  disconnectMailbox,
  fetchAdminConsent,
  fetchMailbox,
  saveMailboxApp,
  type AdminConsent,
  type Mailbox,
} from "./api";
import { Loading, Notice, Problem } from "./parts";

/** The start of the toast when each step fails; the reason follows. */
const FAILED: Record<string, string> = {
  disconnect: "The mailbox was not disconnected.",
  check: "Sam couldn't check the mailbox.",
  microsoft: "The Microsoft sign-in didn't start.",
  consent: "The approval email didn't load.",
  save: "The Google details were not saved.",
  connect: "The Google sign-in didn't start.",
};

/** What came back from Google or Microsoft, read from the address when the person returns. */
export interface Returned {
  good: boolean;
  text: string;
  /** The organization lets only IT approve new apps: show the approval email. */
  needsAdmin?: boolean;
}

/** Turn the `mailbox=` result in the return address into what the Mailbox tab shows. */
export function returnedFrom(result: string, query: URLSearchParams): Returned {
  const address = query.get("address") ?? "your mailbox";
  const message = query.get("message") ?? "";
  if (result === "connected") {
    return { good: true, text: `Connected. Sam can now send from ${address}.` };
  }
  if (result === "needs_it_setup") {
    return {
      good: false,
      text:
        message ||
        `You're signed in, but you can't send as ${address} yet. Ask your IT team to give you "Send As" on it.`,
    };
  }
  if (result === "admin_consent") {
    return {
      good: false,
      needsAdmin: true,
      text:
        message ||
        "Your organization lets only an IT administrator approve new apps. Send them the approval email below.",
    };
  }
  if (result === "admin_approved") {
    return {
      good: true,
      text: "Your IT administrator approved Sam. Now sign in with Microsoft to connect the mailbox.",
    };
  }
  return { good: false, text: message || "The mailbox could not be connected. Try again." };
}

type Provider = "microsoft" | "google";

const stateText: Record<Mailbox["state"], string> = {
  none: "Not connected",
  app_saved: "Ready to sign in",
  connected: "Connected",
  needs_reconnect: "Needs attention",
  needs_it_setup: "Waiting for IT",
};

const tone: Record<Mailbox["state"], string> = {
  none: "quiet",
  app_saved: "accent",
  connected: "good",
  needs_reconnect: "accent",
  needs_it_setup: "accent",
};

const providerName: Record<Provider, string> = {
  microsoft: "Microsoft 365",
  google: "Google",
};

async function copyText(value: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(value);
    return true;
  } catch {
    // It is on screen to copy by hand.
    return false;
  }
}

export function MailboxTab({
  canManage,
  returned,
  onChanged,
}: {
  canManage: boolean;
  returned: Returned | null;
  onChanged: () => void;
}) {
  const { tenant } = useWorkspace();
  const [mailbox, setMailbox] = useState<Mailbox | null>(null);
  const [provider, setProvider] = useState<Provider>("microsoft");
  const [busy, setBusy] = useState("");
  const [loadError, setLoadError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [removing, setRemoving] = useState(false);
  const [showReturned, setShowReturned] = useState(true);
  const toast = useToast();

  useEffect(() => {
    let current = true;
    setLoadError("");
    fetchMailbox(tenant.id)
      .then((found) => {
        if (!current) return;
        setMailbox(found);
        // A Google client saved earlier, or Microsoft not offered here, opens on Google.
        const google =
          (found.state !== "none" && found.provider === "google") || !found.microsoft_available;
        setProvider(google ? "google" : "microsoft");
      })
      .catch((caught: unknown) => {
        if (current) setLoadError(messageOf(caught));
      });
    return () => {
      current = false;
    };
  }, [tenant.id, attempt]);

  /** Runs one step. A failure shows in a toast that can try the step again. */
  const run: Run = async (name, work) => {
    setBusy(name);
    // What came back from the sign-in is out of date once the person does something else.
    setShowReturned(false);
    try {
      await work();
    } catch (caught) {
      toast.error(`${FAILED[name] ?? "That didn't work."} ${messageOf(caught)}`, {
        label: "Try again",
        run: () => void run(name, work),
      });
    } finally {
      setBusy("");
    }
  };

  if (!mailbox) return <Loading what="Your mailbox" error={loadError} onRetry={() => setAttempt((n) => n + 1)} />;
  const state = mailbox.state;
  // Signed in at least once. Before that the provider can still be changed freely.
  const active = state !== "none" && state !== "app_saved";
  // Once a mailbox is signed in, its provider is fixed until it is disconnected.
  const shown: Provider = active ? mailbox.provider : provider;

  const disconnect = () =>
    void run("disconnect", async () => {
      setMailbox(await disconnectMailbox(tenant.id));
      setRemoving(false);
      toast.success("Disconnected. The mailbox and its sign-in were removed.");
      onChanged();
    });

  const checkAgain = () =>
    void run("check", async () => {
      setMailbox(await checkSharedMailbox(tenant.id));
      toast.success(`Sam can send from ${mailbox.address} now.`);
      onChanged();
    });

  return (
    <>
      {showReturned && returned?.good ? <Notice>{returned.text}</Notice> : null}
      <Problem text={showReturned && returned && !returned.good ? returned.text : ""} />
      {mailbox.available ? null : (
        <p className="error" role="alert">
          Mailbox connections are not switched on for this server yet. Ask your administrator to
          set the secret key and the public address of this server.
        </p>
      )}

      <section className="ad-card ad-card-pad sam-card" aria-labelledby="mb-title">
        <div className="sam-row-head">
          <h2 id="mb-title">{active ? `${providerName[mailbox.provider]} mailbox` : "Mailbox"}</h2>
          <span className="ws-chip" data-tone={tone[state]}>
            {stateText[state]}
          </span>
        </div>
        <Status mailbox={mailbox} />
        {canManage ? (
          <div className="ws-actions">
            {state === "needs_it_setup" ? (
              <button type="button" className="button" disabled={busy !== ""} onClick={checkAgain}>
                {busy === "check" ? "Checking..." : "Check again"}
              </button>
            ) : null}
            {state !== "none" && !removing ? (
              <button type="button" className="ws-link" onClick={() => setRemoving(true)}>
                Disconnect
              </button>
            ) : null}
          </div>
        ) : (
          <p className="ws-muted">Only an administrator can change the mailbox.</p>
        )}
        {removing ? (
          <div className="sam-confirm">
            <p>
              Disconnect this mailbox and stop sending? Emails already sent stay sent. You can
              also take access away at{" "}
              {mailbox.provider === "microsoft"
                ? "myapps.microsoft.com"
                : "myaccount.google.com/permissions"}
              .
            </p>
            <div className="ws-actions">
              <button
                type="button"
                className="button button-secondary"
                disabled={busy !== ""}
                onClick={disconnect}
              >
                Yes, disconnect
              </button>
              <button type="button" className="ws-link" onClick={() => setRemoving(false)}>
                Keep it
              </button>
            </div>
          </div>
        ) : null}
      </section>

      {canManage && !active ? (
        <fieldset className="ad-card ad-card-pad sam-card sam-providers">
          <legend>Where is your email?</legend>
          <div className="sam-provider-grid">
            <ProviderChoice
              value="microsoft"
              chosen={provider}
              onChoose={setProvider}
              title="Microsoft 365 or Outlook"
              detail="Work email on Microsoft 365, Exchange Online or GoDaddy Microsoft 365, or an Outlook.com address."
              note={mailbox.microsoft_available ? "Sign in only. Nothing to set up." : "Not switched on here yet"}
            />
            <ProviderChoice
              value="google"
              chosen={provider}
              onChoose={setProvider}
              title="Google Workspace or Gmail"
              detail="Email on Google Workspace, including Wix mailboxes."
              note="A one-time setup in Google Cloud"
            />
          </div>
        </fieldset>
      ) : null}

      {canManage && shown === "microsoft" ? (
        <MicrosoftPanel
          mailbox={mailbox}
          busy={busy}
          run={run}
          showAdmin={Boolean(returned?.needsAdmin)}
        />
      ) : null}
      {canManage && shown === "google" ? (
        <GooglePanel
          mailbox={mailbox}
          busy={busy}
          run={run}
          onSaved={(next) => {
            setMailbox(next);
            toast.success("Google details saved. Now sign in with your Google account.");
            onChanged();
          }}
        />
      ) : null}
    </>
  );
}

function Status({ mailbox }: { mailbox: Mailbox }) {
  const { state, provider } = mailbox;
  const reading = mailbox.can_read
    ? "Sam also looks for replies to the emails it sent. It keeps only the sender, the subject and a short preview of those replies, and ignores everything else in your mailbox."
    : "Sam cannot see replies yet. Sign in again and approve reading replies, so people who answer stop getting follow-ups.";
  if (state === "connected") {
    return (
      <>
        <p>
          Sam sends from <strong>{mailbox.address}</strong>
          {mailbox.connected_user ? (
            <>
              , a shared mailbox, signed in as <strong>{mailbox.connected_user}</strong>
            </>
          ) : null}
          . {reading}
        </p>
        {mailbox.personal ? (
          <p className="ws-banner" role="status">
            <strong>This is a personal Outlook.com address.</strong> Sam sends at most{" "}
            {mailbox.daily_cap_limit ?? 100} emails a day from it, and mail from personal
            addresses lands in spam more often. A work address on your own domain works better.
          </p>
        ) : null}
      </>
    );
  }
  if (state === "needs_it_setup") {
    return (
      <p>
        You're signed in as <strong>{mailbox.connected_user}</strong>, but you can't send as{" "}
        <strong>{mailbox.address}</strong> yet. Ask your IT team to give you{" "}
        <strong>Send As</strong> on it (Exchange admin center &gt; Recipients &gt; Mailboxes &gt;{" "}
        {mailbox.address} &gt; Delegation &gt; Send As). It can take up to an hour to work. Then
        choose Check again.
      </p>
    );
  }
  if (state === "needs_reconnect") {
    return (
      <p>
        {providerName[provider]} stopped accepting the connection. Someone may have removed
        access or changed the password. Sign in again to start sending.
      </p>
    );
  }
  if (state === "app_saved" && provider === "google") {
    return (
      <p>
        Your credentials are saved. Sign in with the Google account of the mailbox Sam should
        send from, and approve sending.
      </p>
    );
  }
  return (
    <p>
      Sam sends email from your own mailbox, so it goes out under your name and replies come back
      to you. Choose where your email is, then sign in.
    </p>
  );
}

function ProviderChoice({
  value,
  chosen,
  onChoose,
  title,
  detail,
  note,
}: {
  value: Provider;
  chosen: Provider;
  onChoose: (value: Provider) => void;
  title: string;
  detail: string;
  note: string;
}) {
  return (
    <label className="sam-provider" data-chosen={chosen === value}>
      <input
        type="radio"
        name="mailbox-provider"
        value={value}
        checked={chosen === value}
        onChange={() => onChoose(value)}
      />
      <span>
        <strong>{title}</strong>
        <span className="ws-muted">{detail}</span>
        <span className="sam-provider-note">{note}</span>
      </span>
    </label>
  );
}

type Run = (name: string, work: () => Promise<void>) => Promise<void>;

function MicrosoftPanel({
  mailbox,
  busy,
  run,
  showAdmin,
}: {
  mailbox: Mailbox;
  busy: string;
  run: Run;
  showAdmin: boolean;
}) {
  const { tenant } = useWorkspace();
  const ours = mailbox.provider === "microsoft" && mailbox.state !== "none";
  const [kind, setKind] = useState<"own" | "shared">(ours ? mailbox.mailbox_type : "own");
  const [shared, setShared] = useState(ours && mailbox.mailbox_type === "shared" ? mailbox.address : "");
  const [read, setRead] = useState(true);
  const [consent, setConsent] = useState<AdminConsent | null>(null);
  const [copied, setCopied] = useState("");
  const [askIt, setAskIt] = useState(showAdmin);
  const signedIn = ours && mailbox.state !== "app_saved";
  const usable = mailbox.available && mailbox.microsoft_available;

  useEffect(() => {
    if (!showAdmin || !usable) return;
    let current = true;
    fetchAdminConsent(tenant.id)
      .then((found) => {
        if (current) setConsent(found);
      })
      .catch(() => undefined);
    return () => {
      current = false;
    };
  }, [showAdmin, usable, tenant.id]);

  const signIn = (event: FormEvent) => {
    event.preventDefault();
    void run("microsoft", async () => {
      const { url } = await connectMicrosoft(tenant.id, {
        mailbox_type: kind,
        shared_address: kind === "shared" ? shared : "",
        read_replies: read,
        // Signing in again: Microsoft's page starts with the same person filled in.
        login_hint: signedIn ? mailbox.connected_user || mailbox.address : "",
      });
      window.location.assign(url);
    });
  };

  const loadConsent = () =>
    void run("consent", async () => {
      setConsent(await fetchAdminConsent(tenant.id));
      setAskIt(true);
    });

  const copy = async (name: string, value: string) => {
    if (await copyText(value)) {
      setCopied(name);
      window.setTimeout(() => setCopied(""), 2000);
    }
  };

  if (!mailbox.microsoft_available) {
    return (
      <section className="ad-card ad-card-pad sam-card">
        <h2>Microsoft 365 or Outlook</h2>
        <p className="ws-muted">
          Microsoft mailboxes are not switched on for this server yet. Connect Answer support can
          turn them on. Until then you can connect a Google mailbox.
        </p>
      </section>
    );
  }

  return (
    <>
      <form className="ad-card ad-card-pad sam-card" onSubmit={signIn} noValidate>
        <h2>{signedIn ? "Sign in again" : "Connect with Microsoft"}</h2>
        <fieldset className="sam-radios">
          <legend>Which mailbox should Sam send from?</legend>
          <label className="sam-switch">
            <input
              type="radio"
              name="ms-kind"
              checked={kind === "shared"}
              onChange={() => setKind("shared")}
            />
            <span>
              <strong>A shared mailbox for Sam</strong> (recommended), such as sam@yourcompany.com.
              Your own inbox stays separate. You need <strong>Send As</strong> on it.
            </span>
          </label>
          <label className="sam-switch">
            <input
              type="radio"
              name="ms-kind"
              checked={kind === "own"}
              onChange={() => setKind("own")}
            />
            <span>
              <strong>My own mailbox.</strong> Sam's emails go out from the address you sign in
              with, and show in your Sent Items.
            </span>
          </label>
        </fieldset>
        {kind === "shared" ? (
          <Field
            id="ms-shared"
            label="Shared mailbox address"
            type="email"
            placeholder="sam@yourcompany.com"
            autoComplete="off"
            spellCheck={false}
            hint="Sign in next with your own work account. Sam sends one short check email from the shared mailbox to you."
            value={shared}
            onChange={(event) => setShared(event.target.value)}
          />
        ) : null}
        <label className="sam-switch">
          <input type="checkbox" checked={read} onChange={(event) => setRead(event.target.checked)} />
          <span>
            Let Sam read replies, so people who answer stop getting follow-ups and interested ones
            reach Hot leads. Sam keeps only replies to its own emails.
          </span>
        </label>
        <div className="ws-actions">
          <button
            type="submit"
            className="button"
            disabled={busy !== "" || !usable || (kind === "shared" && !shared.includes("@"))}
          >
            {busy === "microsoft" ? "Opening Microsoft..." : "Sign in with Microsoft"}
          </button>
          {!askIt ? (
            <button type="button" className="ws-link" disabled={busy !== ""} onClick={loadConsent}>
              Does your IT team approve new apps?
            </button>
          ) : null}
        </div>
      </form>

      {askIt ? (
        <section className="ad-card ad-card-pad sam-card" aria-labelledby="ms-it-title">
          <h2 id="ms-it-title">Ask IT to approve Sam</h2>
          <p className="ws-muted">
            Some organizations let only an administrator approve new apps. If Microsoft said{" "}
            <em>Need admin approval</em>, send this to your IT team. They approve once for
            everyone, then you sign in again.
          </p>
          {consent ? (
            <>
              <div className="sam-copy">
                <code>{consent.url}</code>
                <button type="button" className="ws-link" onClick={() => void copy("url", consent.url)}>
                  {copied === "url" ? "Copied" : "Copy link"}
                </button>
              </div>
              <div className="sam-it-email">
                <p>
                  <strong>Subject:</strong> {consent.subject}
                </p>
                <pre>{consent.body}</pre>
              </div>
              <div className="ws-actions">
                <button
                  type="button"
                  className="button button-secondary"
                  onClick={() => void copy("email", `${consent.subject}\n\n${consent.body}`)}
                >
                  {copied === "email" ? "Copied" : "Copy the email"}
                </button>
                <a
                  className="ws-link"
                  href={`mailto:?subject=${encodeURIComponent(consent.subject)}&body=${encodeURIComponent(consent.body)}`}
                >
                  Open in your email app
                </a>
              </div>
            </>
          ) : (
            <p className="ws-muted">Loading the approval link...</p>
          )}
        </section>
      ) : null}

      <details className="ad-card ad-card-pad sam-card sam-guide">
        <summary>How to make a shared mailbox for Sam</summary>
        <ol>
          <li>
            In the <strong>Microsoft 365 admin center</strong>, open{" "}
            <strong>Teams &amp; groups &gt; Shared mailboxes</strong> and add one, such as
            sam@yourcompany.com. Shared mailboxes need no license.
          </li>
          <li>
            Add yourself as a member, and give yourself <strong>Send As</strong> (in the Exchange
            admin center: Recipients &gt; Mailboxes &gt; the shared mailbox &gt; Delegation).
          </li>
          <li>Wait up to an hour for it to take effect, then sign in here.</li>
        </ol>
        <p className="ws-muted">
          Sam asks Microsoft only to sign you in, send email, and (if you allow it) read replies.
          It never creates drafts or deletes mail. You can remove it any time at
          myapps.microsoft.com.
        </p>
      </details>
    </>
  );
}

function GooglePanel({
  mailbox,
  busy,
  run,
  onSaved,
}: {
  mailbox: Mailbox;
  busy: string;
  run: Run;
  onSaved: (next: Mailbox) => void;
}) {
  const { tenant } = useWorkspace();
  const ours = mailbox.provider === "google" && mailbox.state !== "none";
  const [clientId, setClientId] = useState(ours ? mailbox.client_id : "");
  const [clientSecret, setClientSecret] = useState("");
  const [copied, setCopied] = useState(false);
  const state = ours ? mailbox.state : "none";

  const save = (event: FormEvent) => {
    event.preventDefault();
    void run("save", async () => {
      const next = await saveMailboxApp(tenant.id, {
        client_id: clientId,
        client_secret: clientSecret,
      });
      // The secret is on the server now. Do not keep it in the page.
      setClientSecret("");
      onSaved(next);
    });
  };

  const connect = () =>
    void run("connect", async () => {
      const { url } = await connectMailbox(tenant.id);
      window.location.assign(url);
    });

  const copy = async (value: string) => {
    if (await copyText(value)) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    }
  };

  return (
    <>
      {state !== "none" ? (
        <section className="ad-card ad-card-pad sam-card">
          <h2>Sign in with Google</h2>
          <p className="ws-muted">
            Sign in with the Google account of the mailbox Sam should send from, and approve every
            box on Google's page.
          </p>
          <button
            type="button"
            className={state === "connected" ? "button button-secondary" : "button"}
            disabled={busy !== "" || !mailbox.available}
            onClick={connect}
          >
            {busy === "connect"
              ? "Opening Google..."
              : state === "connected"
                ? "Sign in again"
                : "Sign in with Google"}
          </button>
        </section>
      ) : null}

      <form className="ad-card ad-card-pad sam-card" onSubmit={save} noValidate>
        <h2>{state === "none" ? "Your Google credentials" : "Replace your Google credentials"}</h2>
        <Field
          id="mb-client-id"
          label="Client ID"
          placeholder="123456789-abc.apps.googleusercontent.com"
          autoComplete="off"
          spellCheck={false}
          value={clientId}
          onChange={(event) => setClientId(event.target.value)}
        />
        <Field
          id="mb-client-secret"
          label="Client secret"
          type="password"
          placeholder={state === "none" ? "GOCSPX-..." : "Enter again to replace"}
          autoComplete="new-password"
          spellCheck={false}
          hint="Stored encrypted. It is never shown again."
          value={clientSecret}
          onChange={(event) => setClientSecret(event.target.value)}
        />
        <button
          type="submit"
          className="button"
          disabled={busy !== "" || !clientId.trim() || !clientSecret.trim() || !mailbox.available}
        >
          {busy === "save" ? "Saving..." : "Save credentials"}
        </button>
        {state !== "none" ? (
          <p className="ws-hint">Saving new credentials signs the mailbox out until you sign in again.</p>
        ) : null}
      </form>

      <details className="ad-card ad-card-pad sam-card sam-guide" open={state === "none"}>
        <summary>How to get a client ID and secret</summary>
        <p className="ws-muted">
          You make these once, in your own Google Cloud project. Wix email runs on Google
          Workspace, so use the Google account you sign in to Gmail with. Doing it in your own
          Google organization means Google does not need to review anything.
        </p>
        <ol>
          <li>
            Go to <strong>console.cloud.google.com</strong>, sign in with that Google account, and
            create a project. Under <strong>Location</strong>, pick your organization (your
            company's domain), not <strong>No organization</strong>.
          </li>
          <li>
            Open <strong>APIs &amp; Services &gt; Library</strong>, find <strong>Gmail API</strong>{" "}
            and turn it on.
          </li>
          <li>
            Open <strong>Google Auth Platform</strong> (or OAuth consent screen) and click{" "}
            <strong>Get started</strong>. Give the app a name and your email, choose{" "}
            <strong>Internal</strong> on the <strong>Audience</strong> step, add your email as the
            contact, and click <strong>Create</strong>.
          </li>
          <li>
            Open <strong>Data Access &gt; Add or remove scopes</strong>. Under{" "}
            <strong>Manually add scopes</strong> paste{" "}
            <code>https://www.googleapis.com/auth/gmail.send</code> and{" "}
            <code>https://www.googleapis.com/auth/gmail.readonly</code> (to see replies), click{" "}
            <strong>Add to table</strong>, <strong>Update</strong>, then <strong>Save</strong>.
          </li>
          <li>
            Open <strong>Clients &gt; Create client</strong>. Choose <strong>Web application</strong>
            . Under <strong>Authorized redirect URIs</strong> add this address exactly:
            <div className="sam-copy">
              <code>{mailbox.redirect_uri}</code>
              <button type="button" className="ws-link" onClick={() => void copy(mailbox.redirect_uri)}>
                {copied ? "Copied" : "Copy"}
              </button>
            </div>
          </li>
          <li>Copy the Client ID and Client secret into the form above, then sign in.</li>
        </ol>
        <p className="ws-muted">
          If Internal is not offered, either the project was created under No organization
          (make a new project and pick your organization under Location), or your Google account
          is a personal Gmail account, not part of Google Workspace. For a personal account,
          choose External, add yourself as a test user, then publish the app (Audience &gt;
          Publish app); an app left in Testing loses its sign-in after 7 days. Google may show
          a warning screen that you can continue past for your own account.
        </p>
      </details>
    </>
  );
}

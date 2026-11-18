import { useCallback, useEffect, useState, type FormEvent } from "react";

import { messageOf } from "../auth/api";
import { useWorkspace } from "../workspace/WorkspaceContext";
import { fetchProfile, readWebsite, type BusinessProfile } from "./api";
import { Notice, Problem, when } from "./parts";

function List({ title, items }: { title: string; items: string[] }) {
  if (items.length === 0) return null;
  return (
    <div>
      <h3>{title}</h3>
      <ul className="sam-plain">
        {items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </div>
  );
}

/** Read the whole website, show what Sam learned about the business, and keep it fresh. */
export function WebsiteCard({ onLearned }: { onLearned: () => void }) {
  const { tenant } = useWorkspace();
  const [profile, setProfile] = useState<BusinessProfile | null>(null);
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const found = await fetchProfile(tenant.id);
      setProfile(found);
      return found;
    } catch (caught) {
      setError(messageOf(caught));
      return null;
    }
  }, [tenant.id]);

  useEffect(() => {
    void load();
  }, [load]);

  const latest = profile?.crawls[0];
  const working = latest?.status === "queued" || latest?.status === "running";

  // While a read is going, look again every few seconds.
  useEffect(() => {
    if (!working) return;
    const timer = window.setInterval(() => {
      void load().then((found) => {
        const now = found?.crawls[0];
        if (now && (now.status === "done" || now.status === "failed")) {
          if (now.status === "done") {
            setMessage(
              `Done. Sam read ${now.pages_read} pages and learned ${now.facts_added} new facts.`,
            );
            onLearned();
          }
        }
      });
    }, 3000);
    return () => window.clearInterval(timer);
  }, [working, load, onLearned]);

  const start = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await readWebsite(tenant.id, url || latest?.url || "");
      await load();
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  if (!profile) return <Problem text={error} />;

  return (
    <section className="ad-card ad-card-pad sam-card" aria-labelledby="site-title">
      <div className="sam-row-head">
        <h2 id="site-title">Your website</h2>
        {latest?.status === "done" ? (
          <span className="ws-chip" data-tone="good">
            Read {when(latest.finished_at ?? latest.created_at)}
          </span>
        ) : null}
      </div>
      <p className="ws-muted">
        Sam reads every page of your site (up to 60): what you do, who runs it, your team, how
        to reach you and your prices. It reads it again each month and only adds what is new, so
        what it knows keeps growing.
      </p>
      <form className="ws-search" onSubmit={(event) => void start(event)}>
        <input
          type="url"
          aria-label="Website address"
          placeholder={latest?.url || "https://www.yourbusiness.com"}
          value={url}
          onChange={(event) => setUrl(event.target.value)}
        />
        <button type="submit" className="button" disabled={busy || working || !(url || latest?.url)}>
          {working ? "Reading..." : latest ? "Read it again" : "Read my website"}
        </button>
      </form>
      {working && latest ? (
        <p role="status" className="sam-progress">
          Reading {latest.url}: {latest.pages_read} pages read
          {latest.pages_found ? ` of ${Math.min(latest.pages_found, 60)} found` : ""}. You can
          leave this page; Sam keeps going.
        </p>
      ) : null}
      {latest?.status === "failed" ? <Problem text={latest.error || "The read did not finish."} /> : null}
      {latest?.status === "done" && latest.error ? (
        <p className="ws-banner" role="status">
          {latest.error}
        </p>
      ) : null}
      {message ? <Notice>{message}</Notice> : null}
      <Problem text={error} />

      {profile.found ? (
        <div className="sam-profile">
          <div>
            <h3>{profile.name || "Your business"}</h3>
            {profile.summary ? <p>{profile.summary}</p> : null}
            {profile.audience ? <p className="ws-muted">Serves {profile.audience}</p> : null}
          </div>
          <div className="sam-profile-grid">
            {profile.owner || profile.team.length > 0 ? (
              <div>
                <h3>People</h3>
                <ul className="sam-plain">
                  {profile.owner ? (
                    <li>
                      <strong>{profile.owner.name}</strong>
                      {profile.owner.role ? `, ${profile.owner.role}` : ""}
                    </li>
                  ) : null}
                  {profile.team
                    .filter((member) => member.name !== profile.owner?.name)
                    .map((member) => (
                      <li key={member.name}>
                        {member.name}
                        {member.role ? `, ${member.role}` : ""}
                      </li>
                    ))}
                </ul>
              </div>
            ) : null}
            {profile.emails.length || profile.phones.length || profile.address ? (
              <div>
                <h3>Contact</h3>
                <ul className="sam-plain">
                  {[...profile.emails, ...profile.phones].map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                  {profile.address ? <li>{profile.address}</li> : null}
                  {profile.hours ? <li>{profile.hours}</li> : null}
                </ul>
              </div>
            ) : null}
            <List title="Prices" items={profile.pricing} />
            <List title="Services" items={profile.services} />
            <List title="Proof" items={profile.proof} />
            <List title="Locations" items={profile.locations} />
          </div>
          {profile.missing.length > 0 ? (
            <p className="ws-banner" role="status">
              <strong>Not on your website:</strong> {profile.missing.join(", ")}. Add them below
              with &quot;Type a fact&quot;, so Sam can answer questions about them.
            </p>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}

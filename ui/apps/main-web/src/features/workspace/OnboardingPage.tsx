import { useEffect, useState } from "react";
import { Link } from "react-router";

import { useToast } from "@connect/ui-web";

import { messageOf } from "../../lib/api";
import { EmployeeIcon } from "../employees/EmployeeIcon";
import { fetchOnboarding, requestGoLive, skipSection, type Onboarding, type Section } from "./api";
import { useWorkspace } from "../../app/WorkspaceContext";
import { Loading } from "./Loading";

const sectionPath: Record<string, string> = {
  organization_profile: "/app/profile",
  branches: "/app/branches",
  users: "/app/users",
};

/** A plain instruction for each step. The API's own title and detail sit under it. */
const friendly: Record<string, string> = {
  organization_profile: "Tell us about your business",
  branches: "Add your offices",
  users: "Invite your team",
  branding: "Logo and colors",
  communication: "Email, text and phone",
  compliance: "Integrations and compliance",
};

function Banner({ status }: { status: string }) {
  if (status === "pending_approval") {
    return (
      <p className="ws-banner" role="status">
        <strong>Sent for approval.</strong> Our team is reviewing your organization. We&apos;ll
        contact you when it is approved. You can keep editing your setup in the meantime.
      </p>
    );
  }
  if (status === "active") {
    return (
      <p className="ws-banner" role="status">
        <strong>Your organization is active.</strong>
      </p>
    );
  }
  if (status === "suspended") {
    return (
      <p className="ws-banner" role="status">
        <strong>This organization is suspended.</strong> Contact us to restore access.
      </p>
    );
  }
  return null;
}

function Tick() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" focusable="false">
      <path
        d="M3.5 8.5 6.5 11.5 12.5 5"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export function OnboardingPage() {
  const { tenant } = useWorkspace();
  const [data, setData] = useState<Onboarding | null>(null);
  const [loadError, setLoadError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [busy, setBusy] = useState("");
  const toast = useToast();

  useEffect(() => {
    let current = true;
    setData(null);
    setLoadError("");
    fetchOnboarding(tenant.id)
      .then((found) => {
        if (current) setData(found);
      })
      .catch((caught: unknown) => {
        if (current) setLoadError(messageOf(caught));
      });
    return () => {
      current = false;
    };
  }, [tenant.id, attempt]);

  const act = async (
    key: string,
    action: () => Promise<Onboarding>,
    text: { done: string; failed: string },
  ) => {
    setBusy(key);
    try {
      setData(await action());
      toast.success(text.done);
    } catch (caught) {
      toast.error(`${text.failed} ${messageOf(caught)}`, {
        label: "Try again",
        run: () => void act(key, action, text),
      });
    } finally {
      setBusy("");
    }
  };

  if (!data) {
    return (
      <section className="panel">
        <h1>Setup</h1>
        <Loading what="Your setup" error={loadError} onRetry={() => setAttempt((count) => count + 1)} />
      </section>
    );
  }

  const inSetup = data.lifecycle_status === "onboarding";
  // The API reports the role as it is now, which is fresher than the sign-in snapshot.
  const canManage = data.can_manage;
  const canOpen = (section: Section) =>
    section.status !== "coming_soon" &&
    sectionPath[section.key] !== undefined &&
    !(section.key === "users" && !canManage);

  const steps = data.sections.filter((section) => section.status !== "coming_soon");
  const assisted = data.sections.filter((section) => section.status === "coming_soon");
  // The first step still to do is the one the page points the person at.
  const next = steps.find((section) => section.status === "pending" && canOpen(section));
  const finished = data.completed >= data.total;

  return (
    <>
      <div className="ad-head">
        <div className="az-title">
          <span className="az-title-tile" aria-hidden="true">
            {data.name.charAt(0).toUpperCase()}
          </span>
          <div>
            <h1>{data.name}</h1>
            <p className="ad-sub">
              {data.organization_type_label} · {data.code}
            </p>
          </div>
        </div>
        {next ? (
          <Link className="button" to={sectionPath[next.key] ?? "/app/setup"}>
            {data.completed === 0 ? "Start setup" : "Continue setup"}
          </Link>
        ) : finished ? (
          <Link className="button" to="/app/employees">
            View AI employees
          </Link>
        ) : null}
      </div>

      <Banner status={data.lifecycle_status} />

      <div className="ws-cols">
        <div className="ws-stack">
          <section className="ad-card" aria-labelledby="setup-title">
            <div className="ad-card-head">
              <div>
                <h2 id="setup-title">Setup checklist</h2>
                <p className="ad-muted">
                  {finished
                    ? "Everything is done. You can change any of it at any time."
                    : "Finish these to hire an AI employee. Your progress is saved as you go."}
                </p>
              </div>
            </div>
            <div className="ws-progress-row">
              <div
                className="ws-bar"
                role="progressbar"
                aria-label="Setup progress"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={data.percent}
              >
                <span style={{ width: `${data.percent}%` }} />
              </div>
              <span className="ws-pct">
                {data.completed} of {data.total} done
              </span>
            </div>
            <ol className="ws-check">
              {steps.map((section, index) => {
                const path = sectionPath[section.key];
                const isNext = section.key === next?.key;
                const done = section.status === "completed";
                return (
                  <li
                    key={section.key}
                    data-state={done ? "done" : section.status}
                    data-next={isNext ? "true" : undefined}
                  >
                    <span className="ws-mark" aria-hidden="true">
                      {done ? <Tick /> : index + 1}
                    </span>
                    <div>
                      <h3>
                        {friendly[section.key] ?? section.title}
                        {done ? (
                          <span className="ws-chip" data-tone="good">
                            Done
                          </span>
                        ) : null}
                        {section.status === "skipped" ? (
                          <span className="ws-chip" data-tone="quiet">
                            Skipped
                          </span>
                        ) : null}
                        {section.required && !done ? (
                          <span className="ws-chip" data-tone="accent">
                            Required
                          </span>
                        ) : null}
                      </h3>
                      <p>{section.description}</p>
                    </div>
                    <div className="ws-actions">
                      {canManage && section.skippable && section.status === "pending" ? (
                        <button
                          type="button"
                          className="ws-link"
                          disabled={busy !== ""}
                          onClick={() =>
                            void act(section.key, () => skipSection(tenant.id, section.key), {
                              done: `${friendly[section.key] ?? section.title} skipped.`,
                              failed: `${friendly[section.key] ?? section.title} was not skipped.`,
                            })
                          }
                        >
                          Skip
                          <span className="visually-hidden"> {section.title}</span>
                        </button>
                      ) : null}
                      {canOpen(section) && path ? (
                        <Link className={isNext ? "button" : "button button-secondary"} to={path}>
                          {done ? "Edit" : isNext ? "Start" : "Open"}
                          <span className="visually-hidden"> {section.title}</span>
                        </Link>
                      ) : null}
                    </div>
                  </li>
                );
              })}
            </ol>
          </section>

          {assisted.length > 0 ? (
            <section className="ad-card ad-card-pad" aria-labelledby="assisted-title">
              <h2 id="assisted-title">Set up with our team</h2>
              <p className="ad-muted">
                Our team handles these with you. There is nothing for you to do here yet.
              </p>
              <ul className="ws-rows">
                {assisted.map((section) => (
                  <li key={section.key}>
                    {friendly[section.key] ?? section.title}
                    <span className="ws-chip" data-tone="quiet">
                      With our team
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          ) : null}
        </div>

        <aside className="ws-stack">
          <section className="ad-card ad-card-pad ws-side-card" aria-labelledby="team-title">
            <h2 id="team-title">AI employees</h2>
            <p className="ad-muted">
              {finished
                ? "Your setup is done. Hire your first AI employee."
                : "Available to hire once your setup is done."}
            </p>
            <div className="ws-person">
              <EmployeeIcon who="outbound_sales" />
              <div>
                <strong>Sam</strong>
                <span>Outbound Sales</span>
              </div>
            </div>
            <Link className={finished ? "button" : "button button-secondary"} to="/app/employees">
              View AI employees
            </Link>
          </section>

          {inSetup && canManage ? (
            <section className="ad-card ad-card-pad ws-side-card" aria-labelledby="golive-title">
              <h2 id="golive-title">Go live</h2>
              <p className="ad-muted">
                {data.can_request_go_live
                  ? "Send your organization to our team for approval. Nothing goes live until we approve it."
                  : "Finish the required step first. You can leave and come back."}
              </p>
              <p />
              <button
                type="button"
                className="button button-secondary"
                disabled={!data.can_request_go_live || busy !== ""}
                onClick={() =>
                  void act("go-live", () => requestGoLive(tenant.id), {
                    done: "Your organization was sent to our team for approval.",
                    failed: "Your go-live request was not sent.",
                  })
                }
              >
                {busy === "go-live" ? "Sending..." : "Request go-live"}
              </button>
            </section>
          ) : null}
        </aside>
      </div>
    </>
  );
}

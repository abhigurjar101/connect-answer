import { useEffect, useState } from "react";

import { HomeCards } from "../../app/HomeCards";
import { messageOf } from "../../lib/api";
import { fetchOnboarding } from "./api";
import { Loading } from "./Loading";
import { OnboardingPage } from "./OnboardingPage";
import { useWorkspace } from "../../app/WorkspaceContext";

/**
 * The first screen of the workspace: the classic dashboard's counts the person may see,
 * then the setup steps while the organization still has some to do.
 */
export function WorkspaceHome() {
  const { tenant } = useWorkspace();
  const [done, setDone] = useState<boolean | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let current = true;
    setDone(null);
    setError("");
    fetchOnboarding(tenant.id)
      .then((found) => {
        if (current) setDone(found.completed >= found.total);
      })
      .catch((caught: unknown) => {
        if (current) setError(messageOf(caught));
      });
    return () => {
      current = false;
    };
  }, [tenant.id, attempt]);

  if (done === null) {
    return (
      <>
        <HomeCards />
        <section className="panel">
          <h1>Welcome</h1>
          <Loading what="Your workspace" error={error} onRetry={() => setAttempt((count) => count + 1)} />
        </section>
      </>
    );
  }
  return (
    <>
      <HomeCards />
      <OnboardingPage />
    </>
  );
}

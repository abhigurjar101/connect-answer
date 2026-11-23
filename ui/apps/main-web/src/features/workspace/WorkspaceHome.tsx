import { useEffect, useState } from "react";

import { messageOf } from "../../lib/api";
import { EmployeesPage } from "../employees/EmployeesPage";
import { fetchOnboarding } from "./api";
import { Loading } from "./Loading";
import { OnboardingPage } from "./OnboardingPage";
import { useWorkspace } from "../../app/WorkspaceContext";

/**
 * The first screen of the workspace. While the organization still has setup steps to
 * do, it is the setup page. Once they are done, it is the list of AI employees.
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
      <section className="panel">
        <h1>Welcome</h1>
        <Loading what="Your workspace" error={error} onRetry={() => setAttempt((count) => count + 1)} />
      </section>
    );
  }
  return done ? <EmployeesPage /> : <OnboardingPage />;
}

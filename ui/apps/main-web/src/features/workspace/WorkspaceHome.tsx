import { useEffect, useState } from "react";

import { messageOf } from "../../lib/api";
import { EmployeesPage } from "../employees/EmployeesPage";
import { fetchOnboarding } from "./api";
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
  }, [tenant.id]);

  if (done === null) {
    return (
      <section className="panel">
        <h1>Welcome</h1>
        <p role="status">{error || "Loading..."}</p>
      </section>
    );
  }
  return done ? <EmployeesPage /> : <OnboardingPage />;
}

import { useToast } from "@connect/ui-web";
import { useState } from "react";

import { messageOf } from "../../lib/api";
import type { UiMode } from "./preference";
import { useUiMode } from "./useUiMode";

/**
 * The organization's default look for people who never chose one ("New look" on or off in
 * the header is each person's own choice). Owners and administrators; the API checks again.
 */
export function OrganizationLook() {
  const { preference, setOrganizationDefault } = useUiMode();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const value = preference.organizationDefault ?? "";

  const change = async (next: string) => {
    setBusy(true);
    try {
      await setOrganizationDefault(next ? (next as UiMode) : null);
      toast.success("Default look saved.");
    } catch (error) {
      toast.error(messageOf(error));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="ws-form">
      <h2>Default look</h2>
      <p className="ws-muted">
        What people see when they have not chosen with &quot;New look&quot; in the header. Their own choice always
        wins.
      </p>
      <label className="field" htmlFor="org-default-look">
        <span>Default look for this organization</span>
        <select
          id="org-default-look"
          value={value}
          disabled={busy || preference.offline}
          onChange={(event) => void change(event.target.value)}
        >
          <option value="">New look (the platform default)</option>
          <option value="new">New look</option>
          <option value="classic">Classic look</option>
        </select>
      </label>
    </div>
  );
}

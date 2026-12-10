import { getMessagingSettingsApiV1TenantsTenantIdMessagingSettingsGet, saveMessagingSettingsApiV1TenantsTenantIdMessagingSettingsPut } from "@connect/api-contracts";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { fetchSignInSettings, saveSignInSettings, type SignInSettings } from "../../../../features/workspace/api";
import { guarded } from "../../../../lib/access";
import { Checkbox, FormGrid, LoadState, SelectField, TextField, useClassicAccess } from "../../../components";
import "../admin.css";
import { useAdminAction, useTenantId } from "../shared";
import "./superadmin.css";

/**
 * The old "Tenant Setting" screen: the setting categories on the left (with a search), the
 * chosen category's settings on the right with Save and Cancel. The new API's settings for
 * the organization as a whole are the sign-in rules and the texting quiet hours.
 */

const CATEGORIES = [
  { id: "signin", label: "Sign-in & Security" },
  { id: "messaging", label: "Messaging" },
];

export function TenantSettingPage() {
  const [search, setSearch] = useState("");
  const [chosen, setChosen] = useState("signin");
  const shown = CATEGORIES.filter((item) => item.label.toLowerCase().includes(search.toLowerCase()));
  const current = CATEGORIES.find((item) => item.id === chosen)!;
  return (
    <div className="ca-admin-page">
      <div className="ca-sa-split">
        <section className="cc-card cc-card-body" aria-label="Setting categories">
          <TextField label="Search" value={search} onChange={(event) => setSearch(event.target.value)} />
          <ul className="ca-sa-list">
            {shown.map((item) => (
              <li key={item.id}>
                <button type="button" aria-current={item.id === chosen} onClick={() => setChosen(item.id)}>
                  {item.label}
                </button>
              </li>
            ))}
          </ul>
        </section>
        <section className="cc-card" aria-label={current.label}>
          <div className="cc-card-head">
            <span>{current.label}</span>
          </div>
          <div className="cc-card-body">{chosen === "signin" ? <SignInSettingsForm /> : <MessagingSettingsForm />}</div>
        </section>
      </div>
    </div>
  );
}

function SignInSettingsForm() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const settings = useQuery({ queryKey: ["classic", "admin", "sign-in-settings", tenantId], queryFn: () => fetchSignInSettings(tenantId) });
  return (
    <LoadState loading={settings.isPending} error={settings.error} onRetry={() => void settings.refetch()}>
      {settings.data ? <SignInForm settings={settings.data} readOnly={!access.canManage} /> : null}
    </LoadState>
  );
}

function SignInForm({ settings, readOnly }: { settings: SignInSettings; readOnly: boolean }) {
  const tenantId = useTenantId();
  const { run, busy } = useAdminAction();
  const [twoStep, setTwoStep] = useState(settings.require_two_step);
  const [hours, setHours] = useState(settings.session_hours === null ? "" : String(settings.session_hours));
  const [failures, setFailures] = useState(settings.lockout_failures === null ? "" : String(settings.lockout_failures));
  const [error, setError] = useState("");
  const reset = () => {
    setTwoStep(settings.require_two_step);
    setHours(settings.session_hours === null ? "" : String(settings.session_hours));
    setFailures(settings.lockout_failures === null ? "" : String(settings.lockout_failures));
  };
  const submit = () => {
    const lockout = failures.trim() ? Number(failures) : null;
    if (lockout !== null && (!Number.isInteger(lockout) || lockout < 1)) {
      setError("Enter a whole number of tries.");
      return;
    }
    setError("");
    void run(
      () => saveSignInSettings(tenantId, { require_two_step: twoStep, session_hours: hours ? Number(hours) : null, lockout_failures: lockout }),
      "Tenant setting saved successfully.",
      { refresh: [["classic", "admin", "sign-in-settings", tenantId]] },
    );
  };
  return (
    <>
      <FormGrid>
        <Checkbox label="Require two-step sign-in" checked={twoStep} disabled={readOnly} onChange={(event) => setTwoStep(event.target.checked)} />
        <SelectField
          label="Session Length (hours)"
          placeholder={`Platform default (${settings.platform_session_hours})`}
          options={settings.session_hour_choices.map((choice) => ({ value: String(choice), label: String(choice) }))}
          value={hours}
          disabled={readOnly}
          onChange={(event) => setHours(event.target.value)}
        />
        <TextField
          label="Lock After Wrong Tries"
          inputMode="numeric"
          placeholder={`Platform default (${settings.platform_lockout_failures})`}
          hint={`Locked for ${settings.lockout_minutes} minutes`}
          value={failures}
          disabled={readOnly}
          onChange={(event) => setFailures(event.target.value)}
          error={error}
        />
      </FormGrid>
      {!readOnly ? (
        <div className="ca-admin-actions">
          <button type="button" className="cc-btn" disabled={busy} onClick={submit}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={reset}>
            Cancel
          </button>
        </div>
      ) : null}
    </>
  );
}

const messagingKey = (tenantId: string) => ["classic", "admin", "messaging-settings", tenantId];

function MessagingSettingsForm() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const settings = useQuery({
    queryKey: messagingKey(tenantId),
    queryFn: () => guarded("messaging.see", "the messaging settings", () => getMessagingSettingsApiV1TenantsTenantIdMessagingSettingsGet(tenantId)),
  });
  const { run, busy } = useAdminAction();
  const [draft, setDraft] = useState<{ start: string; end: string; keywords: boolean } | null>(null);
  const readOnly = !access.canWrite("messaging.settings.change");
  const value = draft ?? (settings.data ? { start: settings.data.quiet_start, end: settings.data.quiet_end, keywords: settings.data.keyword_replies ?? false } : null);
  return (
    <LoadState loading={settings.isPending} error={settings.error} onRetry={() => void settings.refetch()}>
      {value ? (
        <>
          <FormGrid>
            <TextField label="Quiet Hours Start" type="time" value={value.start} disabled={readOnly} onChange={(event) => setDraft({ ...value, start: event.target.value })} />
            <TextField label="Quiet Hours End" type="time" value={value.end} disabled={readOnly} onChange={(event) => setDraft({ ...value, end: event.target.value })} />
            <Checkbox label="Answer STOP / HELP keywords" checked={value.keywords} disabled={readOnly} onChange={(event) => setDraft({ ...value, keywords: event.target.checked })} />
          </FormGrid>
          {!readOnly ? (
            <div className="ca-admin-actions">
              <button
                type="button"
                className="cc-btn"
                disabled={busy}
                onClick={() =>
                  void run(
                    () =>
                      guarded("messaging.settings.change", "changing the messaging settings", () =>
                        saveMessagingSettingsApiV1TenantsTenantIdMessagingSettingsPut(tenantId, { quiet_start: value.start, quiet_end: value.end, keyword_replies: value.keywords }),
                      ),
                    "Tenant setting saved successfully.",
                    { refresh: [messagingKey(tenantId)], after: () => setDraft(null) },
                  )
                }
              >
                Save
              </button>
              <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setDraft(null)}>
                Cancel
              </button>
            </div>
          ) : null}
        </>
      ) : null}
    </LoadState>
  );
}

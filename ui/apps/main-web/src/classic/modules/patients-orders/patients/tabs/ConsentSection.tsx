import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Undo2 } from "lucide-react";
import { useState } from "react";

import { useWorkspace } from "../../../../../app/WorkspaceContext";
import {
  CHANNELS,
  PURPOSES,
  REVOKE_HOW,
  SOURCES,
  callTerms,
  channelLabel,
  consentStatus,
  fetchConsentEvents,
  fetchContactPermission,
  purposeLabel,
  recordConsentEvent,
  revokeConsentEvent,
  sourceLabel,
  type ConsentEvent,
} from "../../../../../features/contacts/consentApi";
import { messageOf } from "../../../../../lib/api";
import { Checkbox, Dialog, FormGrid, LoadState, SelectField, TextArea, TextField, useClassicToast } from "../../../../components";

function shortDate(value: string): string {
  return new Date(value).toLocaleDateString("en-US");
}

/**
 * "Contact Permission" on the old Patient Information tab, beside the preferred contact
 * method: may the organization contact the patient on each channel for each purpose and why,
 * and the consent history with recording and revoking. Same calls as the new contact page.
 */
export function ConsentSection({ contactId, canChange }: { contactId: string; canChange: boolean }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const client = useQueryClient();
  const key = ["classic", "po", "consent", tenant.id, contactId];
  const events = useQuery({ queryKey: [...key, "events"], retry: false, queryFn: () => fetchConsentEvents(tenant.id, contactId) });
  const verdicts = useQuery({ queryKey: [...key, "verdicts"], retry: false, queryFn: () => fetchContactPermission(tenant.id, contactId) });
  const [adding, setAdding] = useState(false);
  const [revoking, setRevoking] = useState<ConsentEvent | null>(null);
  const changed = () => void client.invalidateQueries({ queryKey: key });
  const revoke = useMutation({
    mutationFn: ({ id, how }: { id: string; how: string }) => revokeConsentEvent(tenant.id, contactId, id, how),
    onSuccess: () => {
      toast.success("Consent revoked successfully.");
      setRevoking(null);
      changed();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });

  return (
    <section className="pt-section" aria-label="Contact Permission">
      <div className="pt-section-head">
        <span>Contact Permission</span>
        <span className="pt-space" />
        {canChange ? (
          <button type="button" className="cc-icon-button" aria-label="Record Consent" title="Record Consent" onClick={() => setAdding(true)}>
            <Plus size={16} aria-hidden />
          </button>
        ) : null}
      </div>
      <LoadState loading={verdicts.isPending} error={verdicts.error}>
        <table className="pt-table" aria-label="May contact">
          <thead>
            <tr>
              <th>Channel</th>
              <th>Purpose</th>
              <th>May Contact</th>
              <th>Why</th>
            </tr>
          </thead>
          <tbody>
            {verdicts.data?.map((row) => (
              <tr key={`${row.channel}-${row.purpose}`}>
                <td>{channelLabel(row.channel)}</td>
                <td>{purposeLabel(row.purpose)}</td>
                <td>{row.allowed ? "Yes" : "No"}</td>
                <td>{row.reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </LoadState>
      <LoadState loading={events.isPending} error={events.error}>
        <table className="pt-table" aria-label="Consent history">
          <thead>
            <tr>
              <th>Date</th>
              <th>Channel</th>
              <th>Purpose</th>
              <th>Source</th>
              <th>Wording</th>
              <th>Call Terms</th>
              <th>Status</th>
              <th>Action</th>
            </tr>
          </thead>
          <tbody>
            {events.data?.length === 0 ? (
              <tr>
                <td colSpan={8}>No records found.</td>
              </tr>
            ) : null}
            {events.data?.map((row) => (
              <tr key={row.id}>
                <td>{shortDate(row.given_at)}</td>
                <td>{channelLabel(row.channel)}</td>
                <td>{purposeLabel(row.purpose)}</td>
                <td>{sourceLabel(row.source)}</td>
                <td title={row.wording_text}>{row.wording_version}</td>
                <td>{callTerms(row)}</td>
                <td>{consentStatus(row)}</td>
                <td>
                  {canChange && row.active ? (
                    <button type="button" className="cc-icon-button" title="Revoke" aria-label="Revoke" onClick={() => setRevoking(row)}>
                      <Undo2 size={14} aria-hidden />
                    </button>
                  ) : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </LoadState>
      {adding ? <RecordConsentDialog contactId={contactId} onClose={() => setAdding(false)} onSaved={changed} /> : null}
      {revoking ? <RevokeDialog event={revoking} busy={revoke.isPending} onClose={() => setRevoking(null)} onRevoke={(how) => revoke.mutate({ id: revoking.id, how })} /> : null}
    </section>
  );
}

function RevokeDialog({ event, busy, onClose, onRevoke }: { event: ConsentEvent; busy: boolean; onClose: () => void; onRevoke: (how: string) => void }) {
  const [how, setHow] = useState("");
  return (
    <Dialog
      title="Revoke Consent"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn" disabled={!how || busy} onClick={() => onRevoke(how)}>
            Revoke
          </button>
        </>
      }
    >
      <p>
        {channelLabel(event.channel)} for {purposeLabel(event.purpose).toLowerCase()}, given {shortDate(event.given_at)}. It stays in the history.
      </p>
      <SelectField label="How the patient withdrew" required placeholder="Select" options={[...REVOKE_HOW]} value={how} onChange={(change) => setHow(change.target.value)} />
    </Dialog>
  );
}

function RecordConsentDialog({ contactId, onClose, onSaved }: { contactId: string; onClose: () => void; onSaved: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [action, setAction] = useState<"given" | "revoked">("given");
  const [channel, setChannel] = useState("text");
  const [purpose, setPurpose] = useState("care_coordination");
  const [source, setSource] = useState("");
  const [date, setDate] = useState(new Date().toISOString().slice(0, 10));
  const [wording, setWording] = useState("");
  const [version, setVersion] = useState("");
  const [organization, setOrganization] = useState("");
  const [ai, setAi] = useState(false);
  const [recording, setRecording] = useState(false);
  const save = useMutation({
    mutationFn: () =>
      recordConsentEvent(tenant.id, contactId, {
        channel,
        purpose,
        action,
        source,
        given_at: new Date(`${date}T12:00:00`).toISOString(),
        wording_text: action === "given" ? wording : "",
        wording_version: action === "given" ? version : "",
        organization: action === "given" ? organization : "",
        ai_disclosure: channel === "voice" && action === "given" && ai,
        recording_consent: channel === "voice" && action === "given" && recording,
      }),
    onSuccess: () => {
      toast.success(action === "given" ? "Consent recorded successfully." : "Withdrawal recorded successfully.");
      onSaved();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const purposes = action === "revoked" ? [...PURPOSES, { value: "all", label: "Every purpose" }] : [...PURPOSES];
  return (
    <Dialog
      title="Record Consent"
      width={640}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn" disabled={!source || !date || save.isPending} onClick={() => save.mutate()}>
            Save
          </button>
        </>
      }
    >
      <FormGrid>
        <SelectField
          label="What Happened"
          options={[
            { value: "given", label: "The patient agreed" },
            { value: "revoked", label: "The patient withdrew" },
          ]}
          value={action}
          onChange={(change) => {
            const next = change.target.value === "revoked" ? "revoked" : "given";
            setAction(next);
            if (next === "given" && purpose === "all") setPurpose("care_coordination");
          }}
        />
        <SelectField label="Channel" options={[...CHANNELS]} value={channel} onChange={(change) => setChannel(change.target.value)} />
        <SelectField label="Purpose" options={purposes} value={purpose} onChange={(change) => setPurpose(change.target.value)} />
        <SelectField label="Source" required placeholder="Select" options={[...SOURCES]} value={source} onChange={(change) => setSource(change.target.value)} />
        <TextField label="Date" type="date" required value={date} onChange={(change) => setDate(change.target.value)} />
        {action === "given" ? (
          <>
            <TextField label="Wording Version" value={version} onChange={(change) => setVersion(change.target.value)} />
            <TextField label="Organization" value={organization} onChange={(change) => setOrganization(change.target.value)} />
          </>
        ) : null}
      </FormGrid>
      {action === "given" ? <TextArea label="Wording" rows={3} value={wording} onChange={(change) => setWording(change.target.value)} /> : null}
      {action === "given" && channel === "voice" ? (
        <>
          <Checkbox label="Told calls may use an AI voice, and agreed" checked={ai} onChange={(change) => setAi(change.target.checked)} />
          <Checkbox label="Agreed to calls being recorded" checked={recording} onChange={(change) => setRecording(change.target.checked)} />
        </>
      ) : null}
    </Dialog>
  );
}

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";

import { useSession } from "../../../../app/session";
import { forgotPassword, resendVerification } from "../../../../features/auth/api";
import { readBase64, uploadDocument } from "../../../../features/documents/api";
import { addMyRecord, fetchMyRecords, recordText, saveMyRecord, type RecordValue } from "../../../../features/reference/records";
import { setDigitalPin } from "../../../../features/workspace/signInMethodsApi";
import { fetchMfa, fetchPasskeys } from "../../../../features/workspace/api";
import { Card, DataGrid, Dialog, FileUpload, FormGrid, SelectField, TextArea, TextField, type GridColumn } from "../../../components";
import "../admin.css";
import "./other.css";
import { formatDateTime, useAdminAction, useTenantId } from "../shared";

/**
 * The header's "My Profile": the person's name, phones, emails, time zone and picture, with
 * "Change Password", "Reset Digital PIN", "Verify Email" and "Update". The name and email
 * are the account's (changed by an administrator); the rest is the person's own profile in
 * this organization, kept as their personal setup record. Two-step sign-in and passkeys are
 * on the new look's Account security page.
 */

const PROFILE = ["identity", "my_profile"] as const;
const TICKETS = ["identity", "support_tickets"] as const;
const IMAGE_LIMIT = 280 * 1024;

const TEXT_FIELDS: { name: string; label: string; type?: string }[] = [
  { name: "home_phone", label: "Home Phone", type: "tel" },
  { name: "office_phone", label: "Office Phone", type: "tel" },
  { name: "mobile", label: "Mobile", type: "tel" },
  { name: "fax", label: "Fax", type: "tel" },
];

export function MyProfilePage() {
  const { session } = useSession();
  const tenantId = useTenantId();
  const action = useAdminAction();
  const user = session?.user;
  const [first, ...rest] = (user?.full_name ?? "").split(" ");
  const mfa = useQuery({ queryKey: ["classic", "admin", "mfa"], queryFn: fetchMfa, retry: false });
  const passkeys = useQuery({ queryKey: ["classic", "admin", "passkeys"], queryFn: fetchPasskeys, retry: false });
  const key = ["classic", "admin", "my-profile", tenantId];
  const profile = useQuery({ queryKey: key, queryFn: () => fetchMyRecords(tenantId, ...PROFILE), retry: false });
  const row = profile.data?.records[0];
  const fields = profile.data?.list.fields ?? [];
  const choices = (name: string) => (fields.find((field) => field.name === name)?.choices ?? []).map((choice) => ({ value: choice, label: choice.replace(/_/g, " ") }));
  const [draft, setDraft] = useState<Record<string, RecordValue> | null>(null);
  const [pinOpen, setPinOpen] = useState(false);
  const [imageError, setImageError] = useState("");
  const values: Record<string, RecordValue> = draft ?? { ...(row?.values ?? {}) };
  const set = (name: string, value: RecordValue) => setDraft({ ...values, [name]: value });
  const email = user?.email ?? "";

  const pickImage = async (files: File[]) => {
    const file = files[0];
    if (!file) return;
    if (!/^image\/(png|jpeg|gif|webp)$/.test(file.type)) return setImageError("Choose a PNG, JPEG, GIF or WebP picture.");
    if (file.size > IMAGE_LIMIT) return setImageError("The picture is at most 280 KB.");
    setImageError("");
    set("image", `data:${file.type};base64,${await readBase64(file)}`);
  };

  const update = () =>
    void action.run(
      () => (row ? saveMyRecord(tenantId, ...PROFILE, row.id, { values }) : addMyRecord(tenantId, ...PROFILE, { values })),
      "Profile updated successfully.",
      { refresh: [key], after: () => setDraft(null) },
    );

  return (
    <div className="ca-admin-page">
      <Card
        title="My Profile"
        actions={
          <span className="ca-admin-buttons">
            <button
              type="button"
              className="cc-btn cc-btn-stroked"
              disabled={action.busy || !email}
              onClick={() => void action.run(() => forgotPassword("", email), "A link to change your password was sent to your email.")}
            >
              Change Password
            </button>
            <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setPinOpen(true)}>
              Reset Digital PIN
            </button>
          </span>
        }
      >
        <FormGrid>
          <TextField label="First Name" value={first ?? ""} disabled hint="Your name is changed by an administrator." />
          <TextField label="Last Name" value={rest.join(" ")} disabled />
          <SelectField label="Gender" placeholder="Select" options={choices("gender")} value={recordText(values.gender)} onChange={(event) => set("gender", event.target.value)} />
          {TEXT_FIELDS.map((field) => (
            <TextField key={field.name} label={field.label} type={field.type} maxLength={30} value={recordText(values[field.name])} onChange={(event) => set(field.name, event.target.value)} />
          ))}
          <TextField label="Email" value={email} disabled />
          <TextField
            label="Secondary Email"
            type="email"
            maxLength={320}
            value={recordText(values.secondary_email)}
            onChange={(event) => set("secondary_email", event.target.value)}
          />
          <SelectField label="Timezone" placeholder="Select" options={choices("time_zone")} value={recordText(values.time_zone)} onChange={(event) => set("time_zone", event.target.value)} />
        </FormGrid>
        <div className="ca-admin-section-title">Upload Your Profile Image</div>
        <div className="ca-admin-buttons">
          {typeof values.image === "string" && values.image ? <img className="ca-admin-avatar" src={values.image} alt="Your profile" /> : null}
          <FileUpload onFiles={(files) => void pickImage(files)} accept="image/png,image/jpeg,image/gif,image/webp" multiple={false} maxMb={1} label="Drop a picture here or click to browse" />
          {values.image ? (
            <button type="button" className="ca-admin-link" onClick={() => set("image", "")}>
              Remove
            </button>
          ) : null}
        </div>
        {imageError ? (
          <p className="cc-field-error" role="alert">
            {imageError}
          </p>
        ) : null}
        <div className="ca-admin-section-title">Sign-in security</div>
        <p>
          Authenticator app: {mfa.data ? (mfa.data.authenticator ? "On" : "Off") : "-"}. Passkeys: {passkeys.data ? passkeys.data.passkeys.length : "-"}.{" "}
          <Link to="/app/account/security">Manage sign-in security</Link>
        </p>
        <div className="ca-admin-actions">
          <button
            type="button"
            className="cc-btn cc-btn-stroked"
            disabled={action.busy || !email}
            onClick={() => void action.run(() => resendVerification(email), "A verification email was sent.")}
          >
            Verify Email
          </button>
          <button type="button" className="cc-btn" disabled={action.busy || !draft} onClick={update}>
            Update
          </button>
        </div>
      </Card>
      {pinOpen ? <PinDialog onClose={() => setPinOpen(false)} /> : null}
    </div>
  );
}

/** "Reset Digital PIN": the current PIN (when one is set) and the new one, twice. */
function PinDialog({ onClose }: { onClose: () => void }) {
  const action = useAdminAction();
  const [current, setCurrent] = useState("");
  const [pin, setPin] = useState("");
  const [again, setAgain] = useState("");
  const [error, setError] = useState("");
  const save = () => {
    if (!/^\d{4,8}$/.test(pin)) return setError("The PIN is 4 to 8 digits");
    if (pin !== again) return setError("The two PINs are not the same");
    setError("");
    void action.run(() => setDigitalPin(pin, current), "Your digital PIN was changed.", { after: onClose });
  };
  return (
    <Dialog
      title="Reset Digital PIN"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={action.busy} onClick={save}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <FormGrid>
        <TextField label="Current PIN" type="password" inputMode="numeric" autoComplete="off" value={current} hint="Leave empty if you have none yet" onChange={(event) => setCurrent(event.target.value)} />
        <TextField label="New PIN" type="password" inputMode="numeric" autoComplete="off" required value={pin} error={error} onChange={(event) => setPin(event.target.value)} />
        <TextField label="New PIN Again" type="password" inputMode="numeric" autoComplete="off" required value={again} onChange={(event) => setAgain(event.target.value)} />
      </FormGrid>
    </Dialog>
  );
}

interface TicketRow {
  id: string;
  subject: string;
  files: string;
  created_at: string;
}

/**
 * The header's "Support Ticket": From, Subject, Description and attached files, with Send
 * and Cancel. A ticket is kept as the person's own record, its files as documents of the
 * ticket; the tickets sent before are listed below.
 */
export function SupportTicketPage() {
  const { session } = useSession();
  const tenantId = useTenantId();
  const client = useQueryClient();
  const action = useAdminAction();
  const key = ["classic", "admin", "support-tickets", tenantId];
  const tickets = useQuery({ queryKey: key, queryFn: () => fetchMyRecords(tenantId, ...TICKETS), retry: false });
  const [files, setFiles] = useState<File[]>([]);
  const [subject, setSubject] = useState("");
  const [description, setDescription] = useState("");
  const [errors, setErrors] = useState<{ subject?: string; description?: string }>({});
  const from = session?.user.email ?? "";

  const send = () => {
    const found = { subject: subject.trim() ? undefined : "Subject is Required", description: description.trim() ? undefined : "Description is Required" };
    setErrors(found);
    if (found.subject || found.description) return;
    void action.run(
      async () => {
        const ticket = await addMyRecord(tenantId, ...TICKETS, { values: { from_email: from, subject: subject.trim(), description: description.trim(), files: [] } });
        const ids: string[] = [];
        for (const file of files) {
          const document = await uploadDocument(tenantId, {
            owner_type: "support_ticket",
            owner_id: ticket.id,
            kind: "OT",
            title: file.name,
            content_type: file.type || "application/octet-stream",
            data: await readBase64(file),
          });
          ids.push(document.id);
        }
        if (ids.length) await saveMyRecord(tenantId, ...TICKETS, ticket.id, { values: { ...ticket.values, files: ids } });
        return ticket;
      },
      "Your support ticket was sent.",
      {
        after: () => {
          setSubject("");
          setDescription("");
          setFiles([]);
          void client.invalidateQueries({ queryKey: key });
        },
      },
    );
  };

  const rows: TicketRow[] = (tickets.data?.records ?? [])
    .map((record) => ({
      id: record.id,
      subject: recordText(record.values.subject),
      files: String(Array.isArray(record.values.files) ? record.values.files.length : 0),
      created_at: record.created_at,
    }))
    .reverse();
  const columns: GridColumn<TicketRow>[] = [
    { id: "id", header: "Ticket", value: (row) => row.id.slice(0, 8) },
    { id: "subject", header: "Subject" },
    { id: "files", header: "Files" },
    { id: "created_at", header: "Sent On", value: (row) => formatDateTime(row.created_at) },
  ];

  return (
    <div className="ca-admin-page">
      <Card title="Support Ticket">
        <div className="ca-admin-support">
          <div>
            <FormGrid>
              <SelectField label="From" required value={from} options={from ? [{ value: from, label: from }] : []} disabled />
              <TextField label="Subject" required maxLength={2000} value={subject} error={errors.subject} onChange={(event) => setSubject(event.target.value)} />
            </FormGrid>
            <TextArea label="Description" required rows={12} maxLength={20000} value={description} error={errors.description} onChange={(event) => setDescription(event.target.value)} />
          </div>
          <div>
            <FileUpload onFiles={(added) => setFiles((before) => [...before, ...added].slice(0, 5))} maxMb={25} />
            {files.length ? (
              <>
                <div className="ca-admin-section-title">Attached files</div>
                <ul>
                  {files.map((file, index) => (
                    <li key={`${file.name}-${index}`}>
                      {file.name}{" "}
                      <button type="button" className="ca-admin-link" onClick={() => setFiles(files.filter((_, at) => at !== index))}>
                        Remove
                      </button>
                    </li>
                  ))}
                </ul>
              </>
            ) : null}
          </div>
        </div>
        <div className="ca-admin-actions">
          <button type="button" className="cc-btn" disabled={action.busy || !from} onClick={send}>
            Send
          </button>
          <Link className="cc-btn cc-btn-stroked" to="/classic">
            Cancel
          </Link>
        </div>
      </Card>
      {rows.length ? <DataGrid label="Tickets sent" columns={columns} rows={rows} rowKey={(row) => row.id} /> : null}
    </div>
  );
}

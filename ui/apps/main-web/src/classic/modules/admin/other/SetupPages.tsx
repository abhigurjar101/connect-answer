import {
  loaderBatchesApiV1AdminLoaderOrganizationsTenantIdBatchesGet,
  loaderKindsApiV1AdminLoaderKindsGet,
  loaderLoadApiV1AdminLoaderOrganizationsTenantIdBatchesBatchIdLoadPost,
  loaderStageUploadApiV1AdminLoaderOrganizationsTenantIdBatchesPost,
  loaderValidateApiV1AdminLoaderOrganizationsTenantIdBatchesBatchIdValidatePost,
  listAppVersionRulesApiV1AdminAppVersionsGet,
  type AppVersionRuleModel,
  type LoaderBatch,
} from "@connect/api-contracts";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";

import { fetchDocuments, readBase64, saveFile } from "../../../../features/documents/api";
import { fetchDocumentKinds, fetchFaxes, triageFax, type Fax } from "../../../../features/intake/api";
import { fetchMailboxes } from "../../../../features/integrations/adminApi";
import { fetchSettings as fetchMessagingSettings, saveSettings as saveMessagingSettings } from "../../../../features/messaging/api";
import { fetchPortalSettings, savePortalSettings } from "../../../../features/portal/api";
import { addRecord, recordText } from "../../../../features/reference/records";
import { addDraft, fetchDefinitions, saveDraft, stageLabel, type Definition } from "../../../../features/workflows/api";
import { fetchPeople, fetchTeams } from "../../../../features/workspace/api";
import { apiCall, messageOf } from "../../../../lib/api";
import {
  Card,
  Checkbox,
  DataGrid,
  Dialog,
  FileUpload,
  FormGrid,
  LoadState,
  SelectField,
  Tabs,
  TextArea,
  TextField,
  useClassicAccess,
  type GridColumn,
} from "../../../components";
import "../admin.css";
import { GridButtons, formatDateTime, useAdminAction, useTenantId, words } from "../shared";
import "./other.css";
import { RecordGrid, recordsKey, useRecordRow } from "./RecordGrid";

/**
 * The old "Other Setup" pages: New Fax, Facility Portal, Data Migration, Application
 * Version, Automation and AI Config. Their own grids are setup record lists; the rest reads
 * the module that owns it (faxes, portal and messaging settings, the loader, workflows).
 */

/** The organization's people as choices (by user id). */
function usePeopleOptions() {
  const tenantId = useTenantId();
  const people = useQuery({ queryKey: ["classic", "admin", "people", tenantId], queryFn: () => fetchPeople(tenantId), retry: false });
  return (people.data?.members ?? []).map((member) => ({ value: member.user_id, label: member.full_name || member.email }));
}

/** New Fax: tabs Fax (the incoming faxes), Shift and Whitelist Email. */
export function NewFaxPage() {
  const tenantId = useTenantId();
  const teams = useQuery({ queryKey: ["classic", "admin", "teams", tenantId], queryFn: () => fetchTeams(tenantId), retry: false });
  const mailboxes = useQuery({ queryKey: ["classic", "admin", "mailboxes", tenantId], queryFn: () => fetchMailboxes(tenantId), retry: false });
  const groups = (teams.data ?? []).map((team) => ({ value: team.id, label: team.name }));
  const boxes = (mailboxes.data?.mailboxes ?? []).map((box) => ({ value: box.id, label: box.address }));
  return (
    <div className="ca-admin-page">
      <Tabs
        label="New Fax"
        items={[
          { id: "fax", label: "Fax", content: <FaxList /> },
          {
            id: "shift",
            label: "Shift",
            content: (
              <RecordGrid
                owner="intake"
                listKey="fax_shifts"
                label="Fax shifts"
                columns={["Status", { header: "Name", field: "name" }, "Description", "Group", "Start Time", "End Time", "Action"]}
                addLabel="Add Shift"
                options={{ group: groups }}
                storageKey="admin-fax-shifts"
              />
            ),
          },
          {
            id: "email",
            label: "Whitelist Email",
            content: (
              <RecordGrid
                owner="intake"
                listKey="fax_whitelist"
                label="Whitelist email"
                columns={["Status", { header: "Email", field: "mailbox" }, "Whitelist Email", "Whitelist Domain", "First Poll Date", "Created On", "Action"]}
                addLabel="Add Email Config"
                options={{ mailbox: boxes }}
                note={
                  mailboxes.data && !mailboxes.data.app_set_up && mailboxes.data.needs_owner_account ? (
                    <p className="cc-field-hint">{mailboxes.data.needs_owner_account}</p>
                  ) : null
                }
                storageKey="admin-fax-whitelist"
              />
            ),
          },
        ]}
      />
    </div>
  );
}

function FaxList() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const action = useAdminAction();
  const people = usePeopleOptions();
  const key = ["classic", "admin", "faxes", tenantId];
  const faxes = useQuery({ queryKey: key, queryFn: () => fetchFaxes(tenantId) });
  const [chosen, setChosen] = useState<Fax | null>(null);
  const [assigning, setAssigning] = useState(false);
  const [person, setPerson] = useState("");
  const names = new Map(people.map((item) => [item.value, item.label]));
  const columns: GridColumn<Fax>[] = [
    { id: "state", header: "Status", value: (row) => words(row.state) },
    { id: "sender", header: "From" },
    { id: "received_at", header: "Received On", value: (row) => formatDateTime(row.received_at) },
    { id: "page_count", header: "Pages", value: (row) => row.page_count },
    { id: "priority", header: "Priority", value: (row) => words(row.priority) },
    { id: "tag", header: "Tag" },
    { id: "assigned", header: "Assigned", value: (row) => (row.assigned_to ? (names.get(row.assigned_to) ?? "Yes") : "No") },
    { id: "comment", header: "Comment" },
  ];
  return (
    <LoadState loading={faxes.isPending} error={faxes.error} onRetry={() => void faxes.refetch()}>
      <DataGrid
        label="Faxes"
        columns={columns}
        rows={faxes.data ?? []}
        rowKey={(row) => row.id}
        onRowClick={setChosen}
        storageKey="admin-faxes"
        toolbar={
          <GridButtons>
            {access.canWrite("intake.work") ? (
              <button
                type="button"
                className="cc-btn"
                disabled={!chosen}
                onClick={() => {
                  setPerson(chosen?.assigned_to ?? "");
                  setAssigning(true);
                }}
              >
                Assign Fax
              </button>
            ) : null}
            {chosen ? <span>Chosen: {chosen.sender || words(chosen.state)}</span> : null}
            <Link to="/classic/intake">Open Intake</Link>
          </GridButtons>
        }
      />
      {assigning && chosen ? (
        <Dialog
          title="Assign Fax"
          onClose={() => setAssigning(false)}
          actions={
            <>
              <button
                type="button"
                className="cc-btn"
                disabled={action.busy}
                onClick={() =>
                  void action.run(
                    () => triageFax(tenantId, chosen.id, { priority: chosen.priority, tag: chosen.tag, comment: chosen.comment, assigned_to: person || null }),
                    "Saved successfully.",
                    {
                      refresh: [key],
                      after: () => {
                        setAssigning(false);
                        setChosen(null);
                      },
                    },
                  )
                }
              >
                Save
              </button>
              <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setAssigning(false)}>
                Cancel
              </button>
            </>
          }
        >
          <SelectField label="Assign To" placeholder="Nobody" options={people} value={person} onChange={(event) => setPerson(event.target.value)} />
        </Dialog>
      ) : null}
    </LoadState>
  );
}

/** Facility Portal configuration: who gets the portal, which documents it shows, the
 *  section names, and the facility download lists. */
export function FacilityPortalPage() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const action = useAdminAction();
  const key = ["classic", "admin", "portal-settings", tenantId];
  const settings = useQuery({ queryKey: key, queryFn: () => fetchPortalSettings(tenantId) });
  const sections = useRecordRow("portal", "facility_sections");
  const [draft, setDraft] = useState<{ everyone: boolean; kinds: string[] } | null>(null);
  const [sectionDraft, setSectionDraft] = useState<Record<string, string> | null>(null);
  const value = draft ?? { everyone: settings.data?.everyone ?? false, kinds: settings.data?.document_kinds ?? [] };
  const names = sectionDraft ?? {
    facility: recordText(sections.row?.values.facility),
    doctor: recordText(sections.row?.values.doctor),
    download_name: recordText(sections.row?.values.download_name),
  };
  const canChange = access.canWrite("portal.settings.change");
  const canSections = access.canWrite("reference.lists.change");

  const save = async () => {
    if (draft) await action.run(() => savePortalSettings(tenantId, value.everyone, value.kinds), "Saved successfully.", { refresh: [key], after: () => setDraft(null) });
    if (sectionDraft) {
      await sections.save(sectionDraft);
      setSectionDraft(null);
    }
  };

  return (
    <div className="ca-admin-page">
      <LoadState loading={settings.isPending} error={settings.error} onRetry={() => void settings.refetch()}>
        <Card title="Facility Portal">
          <Checkbox
            label="Every patient may use the portal"
            checked={value.everyone}
            disabled={!canChange}
            onChange={(event) => setDraft({ ...value, everyone: event.target.checked })}
          />
          <div className="ca-admin-section-title">Documents shown in the portal</div>
          <FormGrid>
            {(settings.data?.known_kinds ?? []).map((kind) => (
              <Checkbox
                key={kind.code}
                label={kind.label}
                checked={value.kinds.includes(kind.code)}
                disabled={!canChange}
                onChange={(event) =>
                  setDraft({
                    ...value,
                    kinds: event.target.checked ? [...value.kinds, kind.code] : value.kinds.filter((code) => code !== kind.code),
                  })
                }
              />
            ))}
          </FormGrid>
          <div className="ca-admin-section-title">Sections</div>
          <FormGrid>
            <TextField label="Facility" value={names.facility} maxLength={120} disabled={!canSections} onChange={(event) => setSectionDraft({ ...names, facility: event.target.value })} />
            <TextField label="Doctor" value={names.doctor} maxLength={120} disabled={!canSections} onChange={(event) => setSectionDraft({ ...names, doctor: event.target.value })} />
            <TextField
              label="Download Name"
              value={names.download_name}
              maxLength={120}
              disabled={!canSections}
              onChange={(event) => setSectionDraft({ ...names, download_name: event.target.value })}
            />
          </FormGrid>
          {settings.data?.updated_at ? <p className="cc-field-hint">Last changed {formatDateTime(settings.data.updated_at)}</p> : null}
          {canChange || canSections ? (
            <div className="ca-admin-actions">
              <button type="button" className="cc-btn" disabled={action.busy || sections.busy || (!draft && !sectionDraft)} onClick={() => void save()}>
                Save
              </button>
            </div>
          ) : null}
        </Card>
      </LoadState>
      <FacilityDownloads />
    </div>
  );
}

interface Bundle {
  id: string;
  file_count: number;
  size_bytes: number;
}

/** The facility download lists: a zip of a record's documents, kept to download again. */
function FacilityDownloads() {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [ownerType, setOwnerType] = useState("order");
  const [ownerId, setOwnerId] = useState("");
  const [error, setError] = useState("");

  const make = async () => {
    if (!name.trim() || !ownerId.trim()) return setError("Download Name and the record are Required");
    setError("");
    await action.run(
      async () => {
        const documents = await fetchDocuments(tenantId, { owner_type: ownerType, owner_id: ownerId.trim(), limit: 200 });
        if (!documents.rows.length) throw new Error("That record has no documents to download.");
        const bundle = await apiCall<Bundle>(`/tenants/${tenantId}/documents/bundles`, { method: "POST", body: { document_ids: documents.rows.map((doc) => doc.id) } });
        return addRecord(tenantId, "portal", "facility_downloads", {
          values: {
            download_name: name.trim(),
            bundle_id: bundle.id,
            status: "Ready",
            total_documents: documents.rows.length,
            total_zip_files: 1,
            total_zip_size: bundle.size_bytes,
            error_attempts: 0,
          },
        });
      },
      "Saved successfully.",
      { refresh: [recordsKey(tenantId, "portal", "facility_downloads")], after: () => setAdding(false) },
    );
  };

  const download = (bundleId: string) =>
    void action.run(
      async () => {
        const file = await apiCall<{ file_name: string; content_type: string; data: string; version: number }>(`/tenants/${tenantId}/documents/bundles/${bundleId}`);
        saveFile(file);
      },
      "",
    );

  return (
    <>
      <RecordGrid
        owner="portal"
        listKey="facility_downloads"
        label="Facility portal downloads"
        columns={[
          "Download Name",
          "Download Status",
          "Total Documents",
          "Total Zip Files",
          "Total Zip Size",
          "Total Error Attempt",
          "Created On",
          {
            header: "Action",
            value: (row) => recordText(row.values.bundle_id),
            cell: (row) =>
              row.values.bundle_id ? (
                <button
                  type="button"
                  className="ca-admin-link"
                  onClick={(event) => {
                    event.stopPropagation();
                    download(String(row.values.bundle_id));
                  }}
                >
                  Download
                </button>
              ) : null,
          },
        ]}
        extra={
          <button type="button" className="cc-btn" onClick={() => setAdding(true)}>
            Add Download
          </button>
        }
      />
      {adding ? (
        <Dialog
          title="Add Download"
          onClose={() => setAdding(false)}
          actions={
            <>
              <button type="button" className="cc-btn" disabled={action.busy} onClick={() => void make()}>
                Save
              </button>
              <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setAdding(false)}>
                Cancel
              </button>
            </>
          }
        >
          {error ? (
            <div className="cc-alert" data-tone="error" role="alert">
              {error}
            </div>
          ) : null}
          <FormGrid>
            <TextField label="Download Name" required value={name} maxLength={200} onChange={(event) => setName(event.target.value)} />
            <SelectField
              label="Documents Of"
              options={[
                { value: "order", label: "Order" },
                { value: "contact", label: "Patient" },
              ]}
              value={ownerType}
              onChange={(event) => setOwnerType(event.target.value)}
            />
            <TextField label="Record Id" required value={ownerId} maxLength={60} onChange={(event) => setOwnerId(event.target.value)} />
          </FormGrid>
        </Dialog>
      ) : null}
    </>
  );
}

/* ---------- Data Migration ---------- */

/** The old tabs, by the loader's batch status. */
const MIGRATION_TABS: { id: string; label: string; shows: (batch: LoaderBatch) => boolean }[] = [
  { id: "uploaded", label: "Uploaded Files", shows: (batch) => batch.status === "staged" && !batch.job },
  { id: "initiated", label: "Initiated Files", shows: (batch) => batch.status === "validated" && !batch.job },
  { id: "progress", label: "In Progress", shows: (batch) => Boolean(batch.job && batch.job.state !== "done" && batch.job.state !== "failed") },
  { id: "processed", label: "Processed Files", shows: (batch) => batch.status === "loaded" || batch.status === "reconciled" || batch.status === "cleared" },
];

/** Data Migration: upload a file against a template, validate it and load it, through the
 *  staff loader (validate, load, reconcile). Only Connect Answer staff may use it; anyone
 *  else sees the API's refusal. */
export function DataMigrationPage() {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const key = ["classic", "admin", "loader-batches", tenantId];
  const kinds = useQuery({ queryKey: ["classic", "admin", "loader-kinds"], queryFn: () => loaderKindsApiV1AdminLoaderKindsGet(), retry: false });
  const batches = useQuery({ queryKey: key, queryFn: () => loaderBatchesApiV1AdminLoaderOrganizationsTenantIdBatchesGet(tenantId), retry: false });
  const [kind, setKind] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [chosen, setChosen] = useState<LoaderBatch | null>(null);
  const template = kinds.data?.kinds.find((item) => item.kind === kind);

  const upload = () =>
    file &&
    void action.run(
      async () =>
        loaderStageUploadApiV1AdminLoaderOrganizationsTenantIdBatchesPost(tenantId, {
          kind,
          file_name: file.name,
          data: await readBase64(file),
          reason: "Uploaded from Data Migration",
        }),
      "File uploaded successfully.",
      { refresh: [key], after: () => setFile(null) },
    );

  const columns: GridColumn<LoaderBatch>[] = [
    { id: "file_name", header: "File Name" },
    { id: "kind", header: "Template Name", value: (row) => words(row.kind) },
    { id: "status", header: "Status", value: (row) => words(row.job?.state && row.job.state !== "done" ? `${row.job.action} ${row.job.state}` : row.status) },
    { id: "row_count", header: "Total Count", value: (row) => row.row_count },
    { id: "good_rows", header: "Success Count", value: (row) => row.good_rows },
    { id: "error_rows", header: "Failed Count", value: (row) => row.error_rows },
    { id: "created_by", header: "Created By" },
    { id: "created_at", header: "Created On", value: (row) => formatDateTime(row.created_at) },
  ];
  const refusal = kinds.error ?? batches.error;

  return (
    <div className="ca-admin-page">
      <p className="cc-field-hint">Records are loaded by Connect Answer staff: validate the file, then load it. Each load is reconciled afterwards.</p>
      {refusal ? (
        <div className="cc-alert" data-tone="info" role="note">
          {messageOf(refusal)}
        </div>
      ) : (
        <>
          <GridButtons>
            <SelectField
              label="Template"
              placeholder="Select"
              options={(kinds.data?.kinds ?? []).map((item) => ({ value: item.kind, label: words(item.kind) }))}
              value={kind}
              onChange={(event) => setKind(event.target.value)}
            />
            <FileUpload onFiles={(added) => setFile(added[0] ?? null)} maxMb={25} />
            <button type="button" className="cc-btn" disabled={!kind || !file || action.busy} onClick={upload}>
              Upload File
            </button>
            <button
              type="button"
              className="cc-btn cc-btn-stroked"
              disabled={!template}
              onClick={() => {
                if (!template) return;
                const csv = `${template.columns.map((column) => column.name).join(",")}\n`;
                const link = document.createElement("a");
                link.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
                link.download = template.file || `${template.kind}.csv`;
                link.click();
                URL.revokeObjectURL(link.href);
              }}
            >
              Download Template
            </button>
            <button
              type="button"
              className="cc-btn cc-btn-stroked"
              disabled={!chosen || chosen.status !== "staged" || action.busy}
              onClick={() =>
                chosen &&
                void action.run(() => loaderValidateApiV1AdminLoaderOrganizationsTenantIdBatchesBatchIdValidatePost(tenantId, chosen.id, {}), "Validation started.", {
                  refresh: [key],
                })
              }
            >
              Validate File
            </button>
            <button
              type="button"
              className="cc-btn cc-btn-stroked"
              disabled={!chosen || chosen.status !== "validated" || action.busy}
              onClick={() =>
                chosen &&
                void action.run(() => loaderLoadApiV1AdminLoaderOrganizationsTenantIdBatchesBatchIdLoadPost(tenantId, chosen.id, { expected_rows: chosen.good_rows, reason: `Data migration of ${chosen.file_name}`.slice(0, 500) }), "Load started.", { refresh: [key] })
              }
            >
              Load File
            </button>
            {file ? <span>{file.name}</span> : null}
          </GridButtons>
          <LoadState loading={batches.isPending} error={null}>
            <Tabs
              label="Data Migration"
              items={MIGRATION_TABS.map((tab) => ({
                id: tab.id,
                label: tab.label,
                content: (
                  <DataGrid
                    label={tab.label}
                    columns={columns}
                    rows={(batches.data?.batches ?? []).filter(tab.shows)}
                    rowKey={(row) => row.id}
                    onRowClick={setChosen}
                  />
                ),
              }))}
            />
          </LoadState>
        </>
      )}
    </div>
  );
}

/** Application Version: the mobile app versions Connect Answer staff release (staff only;
 *  others see the API's refusal). */
export function ApplicationVersionPage() {
  const versions = useQuery({ queryKey: ["classic", "admin", "app-versions"], queryFn: () => listAppVersionRulesApiV1AdminAppVersionsGet(), retry: false });
  const part = (value: string, index: number) => value.split(".")[index] ?? "";
  const columns: GridColumn<AppVersionRuleModel>[] = [
    { id: "major", header: "Major", value: (row) => part(row.latest, 0) },
    { id: "minor", header: "Minor", value: (row) => part(row.latest, 1) },
    { id: "revision", header: "Revision", value: (row) => part(row.latest, 2) },
    { id: "build", header: "Build", value: (row) => part(row.latest, 3) },
    { id: "platform", header: "Product", value: (row) => (row.platform === "ios" ? "iOS app" : "Android app") },
    { id: "updated_at", header: "Release Date", value: (row) => formatDateTime(row.updated_at) },
    { id: "minimum", header: "Installed", value: (row) => `${row.minimum} or later` },
    { id: "updated_by", header: "Installed Date", value: (row) => row.updated_by },
    { id: "message", header: "ReleaseNote Name" },
  ];
  return (
    <div className="ca-admin-page">
      <DataGrid
        label="Application versions"
        columns={columns}
        rows={versions.data ?? []}
        rowKey={(row) => row.platform}
        loading={versions.isPending}
        error={versions.error ? messageOf(versions.error) : undefined}
      />
    </div>
  );
}

/** Automation: tabs After Hours Auto Text and Automate Workflow Change. */
export function AutomationPage() {
  return (
    <div className="ca-admin-page">
      <Tabs
        label="Automation"
        items={[
          { id: "after-hours", label: "After Hours Auto Text", content: <AfterHours /> },
          { id: "workflow", label: "Automate Workflow Change", content: <AutoMoves /> },
        ]}
      />
    </div>
  );
}

const REPLIES = [
  { name: "reply_1", label: "Replay Message 1" },
  { name: "reply_2", label: "Replay Message 2" },
  { name: "holiday_reply_1", label: "Replay Holiday Message 1" },
  { name: "holiday_reply_2", label: "Replay Holiday Message 2" },
];

function AfterHours() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const action = useAdminAction();
  const key = ["classic", "admin", "messaging-settings", tenantId];
  const settings = useQuery({ queryKey: key, queryFn: () => fetchMessagingSettings(tenantId) });
  const replies = useRecordRow("messaging", "after_hours");
  const [draft, setDraft] = useState<{ start: string; end: string; keywords: boolean } | null>(null);
  const [texts, setTexts] = useState<Record<string, string> | null>(null);
  const value = draft ?? {
    start: settings.data?.quiet_start ?? "",
    end: settings.data?.quiet_end ?? "",
    keywords: settings.data?.keyword_replies ?? false,
  };
  const words_ = texts ?? Object.fromEntries(REPLIES.map((reply) => [reply.name, recordText(replies.row?.values[reply.name])]));
  const canChange = access.canWrite("messaging.settings.change");
  const save = async () => {
    if (draft)
      await action.run(() => saveMessagingSettings(tenantId, value.start, value.end, value.keywords), "Saved successfully.", {
        refresh: [key],
        after: () => setDraft(null),
      });
    if (texts) {
      await replies.save(texts);
      setTexts(null);
    }
  };
  return (
    <LoadState loading={settings.isPending} error={settings.error} onRetry={() => void settings.refetch()}>
      <Card title="After Hours Auto Text">
        <FormGrid>
          <TextField
            label="After Hours Start"
            type="time"
            value={value.start.slice(0, 5)}
            disabled={!canChange}
            onChange={(event) => setDraft({ ...value, start: event.target.value })}
          />
          <TextField
            label="After Hours End"
            type="time"
            value={value.end.slice(0, 5)}
            disabled={!canChange}
            onChange={(event) => setDraft({ ...value, end: event.target.value })}
          />
          <Checkbox
            label="Answer keyword replies (STOP, HELP)"
            checked={value.keywords}
            disabled={!canChange}
            onChange={(event) => setDraft({ ...value, keywords: event.target.checked })}
          />
        </FormGrid>
        {REPLIES.map((reply) => (
          <TextArea
            key={reply.name}
            label={reply.label}
            value={words_[reply.name] ?? ""}
            maxLength={480}
            disabled={!canChange}
            onChange={(event) => setTexts({ ...words_, [reply.name]: event.target.value })}
          />
        ))}
        {canChange ? (
          <div className="ca-admin-actions">
            <button type="button" className="cc-btn" disabled={action.busy || replies.busy || (!draft && !texts)} onClick={() => void save()}>
              Save
            </button>
          </div>
        ) : null}
      </Card>
    </LoadState>
  );
}

interface TimedMove {
  definition: Definition;
  from: string;
  to: string;
  days: number;
}

const toDays = (amount: number | null | undefined, unit: string | null | undefined) =>
  amount ? (unit === "hours" ? amount / 24 : unit === "minutes" ? amount / 1440 : unit === "weeks" ? amount * 7 : amount) : 0;

/** Automate Workflow Change: the timed moves of each workflow (a record moves on by itself
 *  after so many days). Saving changes the workflow as a draft version to approve under
 *  Workflow Status. */
function AutoMoves() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const action = useAdminAction();
  const key = ["classic", "admin", "workflow-definitions", tenantId];
  const definitions = useQuery({
    queryKey: key,
    queryFn: () => fetchDefinitions(tenantId, { limit: 200 }).then((page) => page.rows.filter((row) => row.state !== "retired")),
  });
  const [recordType, setRecordType] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [days, setDays] = useState("");
  const [error, setError] = useState("");
  const rows = definitions.data ?? [];
  const current = rows.filter((row) => row.record_type === recordType).sort((a, b) => b.version - a.version)[0];
  const timed: TimedMove[] = rows
    .filter((row) => row.state === "approved")
    .flatMap((definition) =>
      definition.moves.filter((move) => move.after_amount).map((move) => ({ definition, from: move.from_stage, to: move.to_stage, days: toDays(move.after_amount, move.after_unit) })),
    );
  const columns: GridColumn<TimedMove>[] = [
    { id: "workflow", header: "Workflow", value: (row) => row.definition.name || words(row.definition.record_type) },
    { id: "from", header: "From Workflow Status", value: (row) => stageLabel(row.definition, row.from) },
    { id: "to", header: "To Workflow Status", value: (row) => stageLabel(row.definition, row.to) },
    { id: "days", header: "After (Days)", value: (row) => row.days },
  ];
  const canChange = access.canWrite("workflows.change");

  const save = async () => {
    if (!current || !from || !to) return setError("Workflow, From and To Workflow Status are Required");
    const amount = Number(days);
    if (days !== "" && (!Number.isInteger(amount) || amount < 0 || amount > 365)) return setError("After (Days) is 0 to 365");
    setError("");
    await action.run(
      async () => {
        const draft = current.state === "draft" ? current : await addDraft(tenantId, current.record_type, current.name, "Changed from Automation");
        const moves = draft.moves.map((move) =>
          move.from_stage === from && move.to_stage === to ? { ...move, after_amount: amount || null, after_unit: amount ? ("days" as const) : null } : move,
        );
        return saveDraft(tenantId, draft.id, { moves });
      },
      current.state === "draft" ? "Saved successfully." : "Saved as a draft version. Approve it under Workflow Status to put it to use.",
      { refresh: [key] },
    );
  };

  const moves = (current?.moves ?? []).filter((move) => !from || move.from_stage === from);
  return (
    <LoadState loading={definitions.isPending} error={definitions.error} onRetry={() => void definitions.refetch()}>
      <Card title="Automate Workflow Change">
        {error ? (
          <div className="cc-alert" data-tone="error" role="alert">
            {error}
          </div>
        ) : null}
        <FormGrid>
          <SelectField
            label="Workflow"
            placeholder="Select"
            options={[...new Map(rows.map((row) => [row.record_type, row.name || words(row.record_type)])).entries()].map(([value, label]) => ({ value, label }))}
            value={recordType}
            disabled={!canChange}
            onChange={(event) => {
              setRecordType(event.target.value);
              setFrom("");
              setTo("");
            }}
          />
          <SelectField
            label="From Workflow Status"
            placeholder="Select"
            options={[...new Set((current?.moves ?? []).map((move) => move.from_stage))].map((stage) => ({ value: stage, label: stageLabel(current, stage) }))}
            value={from}
            disabled={!canChange}
            onChange={(event) => {
              setFrom(event.target.value);
              setTo("");
            }}
          />
          <SelectField
            label="To Workflow Status"
            placeholder="Select"
            options={moves.map((move) => ({ value: move.to_stage, label: stageLabel(current, move.to_stage) }))}
            value={to}
            disabled={!canChange}
            onChange={(event) => {
              setTo(event.target.value);
              const move = moves.find((item) => item.to_stage === event.target.value);
              setDays(move?.after_amount ? String(toDays(move.after_amount, move.after_unit)) : "");
            }}
          />
          <TextField label="After (Days)" type="number" min={0} max={365} value={days} disabled={!canChange} onChange={(event) => setDays(event.target.value)} />
        </FormGrid>
        {canChange ? (
          <div className="ca-admin-actions">
            <button type="button" className="cc-btn" disabled={action.busy} onClick={() => void save()}>
              Save
            </button>
          </div>
        ) : null}
      </Card>
      <DataGrid label="Automatic workflow changes" columns={columns} rows={timed} rowKey={(row) => `${row.definition.id}/${row.from}/${row.to}`} />
    </LoadState>
  );
}

/** AI Config: tabs AI Classification and AI Rule. */
export function AiConfigPage() {
  const tenantId = useTenantId();
  const kinds = useQuery({ queryKey: ["classic", "admin", "document-kinds", tenantId], queryFn: () => fetchDocumentKinds(tenantId), retry: false });
  const categories = Object.entries(kinds.data ?? {}).map(([value, label]) => ({ value, label }));
  return (
    <div className="ca-admin-page">
      <p className="cc-field-hint">
        The AI employees (Intake, Sam, Scribe) are set up under <Link to="/classic/employees">AI Employees</Link>.
      </p>
      <Tabs
        label="AI Config"
        items={[
          {
            id: "classification",
            label: "AI Classification",
            content: (
              <RecordGrid
                owner="intake"
                listKey="ai_classifications"
                label="AI classification"
                columns={["Status", "Category", { header: "id", value: (row) => row.id.slice(0, 8) }, "Code", "Description", "Action"]}
                addLabel="Add Classification"
                options={{ category: categories }}
              />
            ),
          },
          {
            id: "rule",
            label: "AI Rule",
            content: (
              <RecordGrid
                owner="intake"
                listKey="ai_rules"
                label="AI rules"
                columns={["Status", { header: "Rule ID", value: (row) => row.id.slice(0, 8) }, "Rule Name", "Acceptance Score", "Action"]}
                addLabel="Add AI Rule"
                dialogTitle="General Information"
              />
            ),
          },
        ]}
      />
    </div>
  );
}

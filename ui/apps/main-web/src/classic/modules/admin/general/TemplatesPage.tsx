import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import {
  fetchFormTemplates,
  saveFormTemplate,
  type OrderFormTemplate,
} from "../../../../features/orders/api";
import { fetchTemplates, resetTemplate, saveTemplate, type Template } from "../../../../features/messaging/api";
import { addLibraryTemplate, fetchLibrary, type LibraryTemplate } from "../../../../features/messaging/libraryApi";
import { putRecord, recordText, type SetupRecord } from "../../../../features/reference/records";
import {
  Checkbox,
  DataGrid,
  Dialog,
  FormGrid,
  LoadState,
  SelectField,
  Tabs,
  TextArea,
  TextField,
  useClassicAccess,
  useConfirm,
  type GridColumn,
} from "../../../components";
import "../admin.css";
import { GridButtons, activeLabel, formatDateTime, useAdminAction, useTenantId, words } from "../shared";
import { RecordGrid, recordsKey, useRecords } from "../other/RecordGrid";

/**
 * The old "Outbound Template" page: tabs Email Template, Text Message Template, Voice
 * Message Template and Delivery Ticket Template. The first three are the messaging
 * module's templates by channel; a template's subject, documents, response action and
 * notification time are its setup record. Added voice scripts go to the template library;
 * added email and text templates are a setup record list. The delivery ticket is the orders
 * module's form wording, one per form kind and order type.
 */

const templatesKey = (tenantId: string) => ["classic", "admin", "templates", tenantId];
const formsKey = (tenantId: string) => ["classic", "admin", "form-templates", tenantId];
const voiceKey = (tenantId: string) => ["classic", "admin", "voice-library", tenantId];

type Channel = "email" | "sms" | "voice";

export function TemplatesPage() {
  return (
    <div className="ca-admin-page">
      <Tabs
        label="Outbound Template"
        items={[
          { id: "email", label: "Email Template", content: <ChannelTemplates channel="email" /> },
          { id: "sms", label: "Text Message Template", content: <ChannelTemplates channel="sms" /> },
          { id: "voice", label: "Voice Message Template", content: <ChannelTemplates channel="voice" /> },
          { id: "pdf", label: "Delivery Ticket Template", content: <DeliveryTicketTemplates /> },
        ]}
      />
    </div>
  );
}

const channelOf = (template: Template): Channel => {
  const channel = template.channel.toLowerCase();
  if (channel.includes("mail")) return "email";
  if (channel.includes("voice") || channel.includes("call")) return "voice";
  return "sms";
};

const templateRef = (template: Pick<Template, "owner" | "key" | "channel">) => `${template.owner}/${template.key}/${template.channel}`;

function ChannelTemplates({ channel }: { channel: Channel }) {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const templates = useQuery({ queryKey: templatesKey(tenantId), queryFn: () => fetchTemplates(tenantId) });
  const extras = useRecords("messaging", "template_extras");
  const [editing, setEditing] = useState<Template | null>(null);
  const rows = (templates.data ?? []).filter((template) => channelOf(template) === channel);
  const canChange = access.canWrite("messaging.templates.change");
  const extraOf = (row: Template) => (extras.data?.records ?? []).find((record) => record.values.template === templateRef(row));

  const columns: GridColumn<Template>[] = [
    { id: "status", header: "Status", value: (row) => (row.built_in && row.version === 0 ? "Default" : "Active") },
    { id: "type", header: "Template Type", value: (row) => words(row.owner) },
    { id: "label", header: "Template Name" },
    { id: "purpose", header: "Communication Template", value: (row) => words(row.purpose) },
    channel === "email"
      ? { id: "subject", header: "Subject", value: (row) => recordText(extraOf(row)?.values.subject) }
      : { id: "body", header: "Message", value: (row) => row.body },
    ...(channel === "email" ? [{ id: "from", header: "Default Email Id", value: () => "" } as GridColumn<Template>] : []),
    { id: "by", header: "Created By", value: (row) => (row.built_in && row.version === 0 ? "Built in" : "") },
    { id: "updated_at", header: "Created On", value: (row) => formatDateTime(row.updated_at) },
  ];

  return (
    <LoadState loading={templates.isPending} error={templates.error} onRetry={() => void templates.refetch()}>
      <DataGrid
        label={`${channel} templates`}
        columns={columns}
        rows={rows}
        rowKey={templateRef}
        onRowClick={canChange ? setEditing : undefined}
        storageKey={`admin-templates-${channel}`}
      />
      <div className="ca-admin-section-title">Added Templates</div>
      {channel === "voice" ? (
        <VoiceLibrary />
      ) : (
        <RecordGrid
          owner="messaging"
          listKey="custom_templates"
          label={`Added ${channel} templates`}
          columns={["Status", "Template Type", "Template Name", ...(channel === "email" ? ["Subject"] : []), "Message", "Created On", "Action"]}
          addLabel="Add Template"
          dialogTitle={channel === "email" ? "Email Template" : "Text message Template"}
          filter={(record) => record.values.channel === channel}
          preset={channel === "email" ? { channel } : { channel, subject: "" }}
        />
      )}
      {editing ? <TemplateDialog template={editing} extra={extraOf(editing)} channel={channel} onClose={() => setEditing(null)} /> : null}
    </LoadState>
  );
}

/** The organization's own voice scripts (the template library), and adding one. */
function VoiceLibrary() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const library = useQuery({ queryKey: voiceKey(tenantId), queryFn: () => fetchLibrary(tenantId, "voice") });
  const [adding, setAdding] = useState(false);
  const uses = Object.entries(library.data?.kinds.find((kind) => kind.kind === "voice")?.uses ?? {}).map(([value, label]) => ({ value, label }));
  const columns: GridColumn<LibraryTemplate>[] = [
    { id: "active", header: "Status", value: (row) => activeLabel(row.active) },
    { id: "use_label", header: "Template Type" },
    { id: "name", header: "Template Name" },
    { id: "body", header: "Message" },
    { id: "updated_at", header: "Created On", value: (row) => formatDateTime(row.updated_at) },
  ];
  return (
    <LoadState loading={library.isPending} error={library.error} onRetry={() => void library.refetch()}>
      <DataGrid
        label="Added voice templates"
        columns={columns}
        rows={library.data?.templates ?? []}
        rowKey={(row) => row.id}
        toolbar={
          access.canWrite("messaging.templates.change") ? (
            <GridButtons>
              <button type="button" className="cc-btn" onClick={() => setAdding(true)}>
                Add Template
              </button>
            </GridButtons>
          ) : undefined
        }
      />
      {adding ? <VoiceDialog uses={uses} onClose={() => setAdding(false)} /> : null}
    </LoadState>
  );
}

function VoiceDialog({ uses, onClose }: { uses: { value: string; label: string }[]; onClose: () => void }) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const [value, setValue] = useState({ use: "", name: "", body: "" });
  const [errors, setErrors] = useState<Record<string, string>>({});
  const save = () => {
    const found: Record<string, string> = {};
    if (!value.use) found.use = "Template Type is Required";
    if (!value.name.trim()) found.name = "Template Name is Required";
    if (!value.body.trim()) found.body = "Message is Required";
    setErrors(found);
    if (Object.keys(found).length) return;
    void action.run(() => addLibraryTemplate(tenantId, { kind: "voice", use: value.use, name: value.name.trim(), body: value.body }), "Saved successfully.", {
      refresh: [voiceKey(tenantId)],
      after: onClose,
    });
  };
  return (
    <Dialog
      title="Voice Message Template"
      width={760}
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
        <SelectField
          label="Template Type"
          required
          placeholder="Select"
          options={uses}
          value={value.use}
          error={errors.use}
          onChange={(event) => setValue({ ...value, use: event.target.value })}
        />
        <TextField label="Template Name" required maxLength={200} value={value.name} error={errors.name} onChange={(event) => setValue({ ...value, name: event.target.value })} />
      </FormGrid>
      <TextArea label="Message" required rows={8} maxLength={9000} value={value.body} error={errors.body} onChange={(event) => setValue({ ...value, body: event.target.value })} />
    </Dialog>
  );
}

function TemplateDialog({
  template,
  extra,
  channel,
  onClose,
}: {
  template: Template;
  extra: SetupRecord | undefined;
  channel: Channel;
  onClose: () => void;
}) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const confirm = useConfirm();
  const [body, setBody] = useState(template.body);
  const [details, setDetails] = useState({
    subject: recordText(extra?.values.subject),
    documents: recordText(extra?.values.documents),
    response_action: recordText(extra?.values.response_action),
    schedule_time: recordText(extra?.values.schedule_time),
  });
  const [error, setError] = useState("");
  const title = channel === "email" ? "Email Template" : "Text message Template";
  const extraLabel = channel === "email" ? "Documents" : "Response Action";
  const extraField = channel === "email" ? "documents" : "response_action";
  const save = () => {
    if (!body.trim()) return setError("Message is Required");
    if (template.limit && body.length > template.limit) return setError(`At most ${template.limit} characters`);
    void action.run(
      async () => {
        if (body !== template.body) await saveTemplate(tenantId, template, body);
        await putRecord(tenantId, "messaging", "template_extras", extra, { values: { template: templateRef(template), ...details } });
      },
      "Saved successfully.",
      { refresh: [templatesKey(tenantId), recordsKey(tenantId, "messaging", "template_extras")], after: onClose },
    );
  };
  return (
    <Dialog
      title={title}
      width={760}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={action.busy} onClick={save}>
            Save
          </button>
          <button
            type="button"
            className="cc-btn cc-btn-stroked"
            disabled={action.busy}
            onClick={async () => {
              if (await confirm({ message: "Go back to the built-in wording?" }))
                void action.run(() => resetTemplate(tenantId, template), "Saved successfully.", {
                  refresh: [templatesKey(tenantId)],
                  after: onClose,
                });
            }}
          >
            Reset
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <FormGrid>
        <TextField label="Template Name" value={template.label} disabled />
        {channel === "email" ? (
          <TextField label="Subject" placeholder="Subject" maxLength={300} value={details.subject} onChange={(event) => setDetails({ ...details, subject: event.target.value })} />
        ) : null}
      </FormGrid>
      <TextArea
        label="Message"
        required
        rows={8}
        value={body}
        error={error}
        hint={template.fields.length ? `Fields: ${template.fields.map((field) => `{${field}}`).join(", ")}` : undefined}
        onChange={(event) => setBody(event.target.value)}
      />
      <div className="ca-admin-section-title">{extraLabel}</div>
      <TextField label={extraLabel} maxLength={500} value={details[extraField]} onChange={(event) => setDetails({ ...details, [extraField]: event.target.value })} />
      <div className="ca-admin-section-title">Schedule Notification Time</div>
      <TextField
        label="Schedule Notification Time"
        type="time"
        value={details.schedule_time}
        onChange={(event) => setDetails({ ...details, schedule_time: event.target.value })}
      />
    </Dialog>
  );
}

const FORM_KINDS = ["delivery_ticket", "pickup_ticket", "abn", "aob", "consent", "order_form", "barcode_label"].map((value) => ({ value, label: words(value) }));

function DeliveryTicketTemplates() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const forms = useQuery({ queryKey: formsKey(tenantId), queryFn: () => fetchFormTemplates(tenantId) });
  const [editing, setEditing] = useState<OrderFormTemplate | "new" | null>(null);
  const canChange = access.canWrite("orders.change");

  const columns: GridColumn<OrderFormTemplate>[] = [
    { id: "kind", header: "Template Type", value: (row) => words(row.kind) },
    { id: "title", header: "Template Name" },
    { id: "order_type", header: "Order Type", value: (row) => row.order_type || "All" },
    { id: "required", header: "Required", value: (row) => (row.required ? "Yes" : "No") },
    { id: "signature", header: "Signature", value: (row) => (row.signature ? "Yes" : "No") },
    { id: "updated_at", header: "Created On", value: (row) => formatDateTime(row.updated_at) },
  ];

  return (
    <LoadState loading={forms.isPending} error={forms.error} onRetry={() => void forms.refetch()}>
      <DataGrid
        label="Delivery ticket templates"
        columns={columns}
        rows={forms.data?.templates ?? []}
        rowKey={(row) => `${row.kind}/${row.order_type}`}
        onRowClick={canChange ? setEditing : undefined}
        toolbar={
          canChange ? (
            <GridButtons>
              <button type="button" className="cc-btn" onClick={() => setEditing("new")}>
                Add Template
              </button>
            </GridButtons>
          ) : undefined
        }
      />
      {editing ? <FormTemplateDialog template={editing === "new" ? null : editing} onClose={() => setEditing(null)} /> : null}
    </LoadState>
  );
}

function FormTemplateDialog({ template, onClose }: { template: OrderFormTemplate | null; onClose: () => void }) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const [value, setValue] = useState({
    kind: template?.kind ?? "",
    order_type: template?.order_type ?? "",
    title: template?.title ?? "",
    wording: template?.wording ?? "",
    required: template?.required ?? false,
    signature: template?.signature ?? false,
    document_kind: template?.document_kind ?? "",
  });
  const [errors, setErrors] = useState<Record<string, string>>({});
  const save = () => {
    const found: Record<string, string> = {};
    if (!value.kind) found.kind = "Template Type is Required";
    if (!value.title.trim()) found.title = "Template Name is Required";
    setErrors(found);
    if (Object.keys(found).length) return;
    void action.run(
      () =>
        saveFormTemplate(tenantId, value.kind, {
          order_type: value.order_type.trim(),
          title: value.title.trim(),
          wording: value.wording,
          required: value.required,
          signature: value.signature,
          document_kind: value.document_kind,
        }),
      "Saved successfully.",
      { refresh: [formsKey(tenantId)], after: onClose },
    );
  };
  return (
    <Dialog
      title="Delivery Ticket Template"
      width={760}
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
        {template ? null : (
          <SelectField
            label="Template Type"
            required
            placeholder="Select"
            options={FORM_KINDS}
            value={value.kind}
            error={errors.kind}
            onChange={(event) => setValue({ ...value, kind: event.target.value })}
          />
        )}
        <TextField label="Template Name" required value={value.title} error={errors.title} onChange={(event) => setValue({ ...value, title: event.target.value })} />
        {template ? (
          <TextField label="Order Type" value={value.order_type || "All"} disabled />
        ) : (
          <TextField
            label="Order Type"
            placeholder="All"
            maxLength={80}
            value={value.order_type}
            onChange={(event) => setValue({ ...value, order_type: event.target.value })}
          />
        )}
        <Checkbox label="Required" checked={value.required} onChange={(event) => setValue({ ...value, required: event.target.checked })} />
        <Checkbox label="Signature" checked={value.signature} onChange={(event) => setValue({ ...value, signature: event.target.checked })} />
      </FormGrid>
      <TextArea label="Wording" rows={10} value={value.wording} onChange={(event) => setValue({ ...value, wording: event.target.value })} />
    </Dialog>
  );
}

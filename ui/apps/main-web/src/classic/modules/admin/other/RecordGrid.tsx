import { useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";

import {
  addRecord,
  fetchRecords,
  recordText,
  removeRecord,
  saveRecord,
  type RecordValue,
  type SetupField,
  type SetupRecord,
} from "../../../../features/reference/records";
import {
  Checkbox,
  DataGrid,
  Dialog,
  FormGrid,
  LoadState,
  SelectField,
  StatusChip,
  TextArea,
  TextField,
  useClassicAccess,
  useConfirm,
  type GridColumn,
  type Option,
} from "../../../components";
import { GridButtons, activeLabel, formatDate, useAdminAction, useTenantId } from "../shared";
import "./other.css";

/**
 * An old setup grid kept as a setup record list (`/reference/records/{owner}/{key}`): the
 * old columns, the old "Add" button and dialog, Edit, Activate / Deactivate and Delete. The
 * API describes the list's fields (labels, kinds, fixed choices); a page passes the choices
 * that come from elsewhere (people, rule sets, another list's rows) as `options`.
 */

export const recordsKey = (tenantId: string, owner: string, key: string) => ["classic", "admin", "records", tenantId, owner, key];

/** One list's rows, for a page that reads a list another grid keeps. */
export function useRecords(owner: string, key: string) {
  const tenantId = useTenantId();
  return useQuery({ queryKey: recordsKey(tenantId, owner, key), queryFn: () => fetchRecords(tenantId, owner, key) });
}

export interface RecordColumn {
  header: string;
  /** The field shown; omitted with `value`. "status", "created_on" and "action" are built in. */
  field?: string;
  value?: (record: SetupRecord) => string;
  cell?: (record: SetupRecord) => ReactNode;
}

export function RecordGrid({
  owner,
  listKey,
  label,
  columns,
  addLabel,
  dialogTitle,
  options = {},
  labels = {},
  note,
  extra,
  storageKey,
  filter,
  preset,
}: {
  owner: string;
  listKey: string;
  label: string;
  /** The old columns. A header named "Status", "Created On" or "Action" is filled in. */
  columns: (string | RecordColumn)[];
  addLabel?: string;
  dialogTitle?: string;
  /** Choices for a field the API leaves open (by field name). */
  options?: Record<string, Option[]>;
  /** Shown names for stored values (by field name), such as a person's name for an id. */
  labels?: Record<string, Map<string, string>>;
  note?: ReactNode;
  extra?: ReactNode;
  storageKey?: string;
  /** Shows only some rows (such as one channel's). */
  filter?: (record: SetupRecord) => boolean;
  /** Values every row added here gets; their fields are left out of the dialog. */
  preset?: Record<string, RecordValue>;
}) {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const confirm = useConfirm();
  const action = useAdminAction();
  const key = recordsKey(tenantId, owner, listKey);
  const records = useQuery({ queryKey: key, queryFn: () => fetchRecords(tenantId, owner, listKey) });
  const [editing, setEditing] = useState<SetupRecord | "new" | null>(null);
  const canChange = access.canWrite("reference.lists.change");
  const fields = records.data?.list.fields ?? [];
  const rows = (records.data?.records ?? []).filter((row) => !filter || filter(row));

  const shown = (field: string, record: SetupRecord) => {
    const value = record.values[field];
    const names = labels[field] ?? new Map((options[field] ?? []).map((option) => [option.value, option.label]));
    if (Array.isArray(value)) return value.map((item) => names.get(item) ?? item).join(", ");
    if (typeof value === "string" && names.has(value)) return names.get(value) ?? value;
    const kind = fields.find((item) => item.name === field)?.kind;
    if (kind === "date" && typeof value === "string") return formatDate(value);
    return recordText(value);
  };

  const remove = async (record: SetupRecord) => {
    if (!(await confirm({ message: `Delete this row from ${label.toLowerCase()}?`, danger: true, confirmLabel: "Delete" }))) return;
    await action.run(() => removeRecord(tenantId, owner, listKey, record.id), "Deleted successfully.", { refresh: [key] });
  };

  const gridColumns: GridColumn<SetupRecord>[] = columns.map((column, index) => {
    const spec: RecordColumn = typeof column === "string" ? { header: column } : column;
    const id = `c${index}`;
    if (spec.header === "Status" && !spec.field && !spec.value)
      return {
        id,
        header: "Status",
        value: (row) => activeLabel(row.active),
        cell: (row) => <StatusChip status={activeLabel(row.active)} />,
      };
    if (spec.header === "Created On" && !spec.field && !spec.value) return { id, header: spec.header, value: (row) => formatDate(row.created_at) };
    if (spec.header === "Action" && !spec.field && !spec.value)
      return {
        id,
        header: "Action",
        value: () => "",
        sortable: false,
        filter: false,
        cell: (row) =>
          canChange ? (
            <span className="ca-admin-buttons">
              <button type="button" className="ca-admin-link" onClick={() => setEditing(row)}>
                Edit
              </button>
              <button type="button" className="ca-admin-link" onClick={() => void remove(row)}>
                Delete
              </button>
            </span>
          ) : null,
      };
    const field = spec.field ?? fields.find((item) => item.label === spec.header)?.name ?? "";
    return { id, header: spec.header, value: spec.value ?? ((row) => (field ? shown(field, row) : "")), cell: spec.cell };
  });

  return (
    <>
      {note}
      <LoadState loading={records.isPending} error={records.error} onRetry={() => void records.refetch()}>
        <DataGrid
          label={label}
          columns={gridColumns}
          rows={rows}
          rowKey={(row) => row.id}
          onRowClick={canChange ? setEditing : undefined}
          storageKey={storageKey}
          toolbar={
            (addLabel && canChange) || extra ? (
              <GridButtons>
                {addLabel && canChange ? (
                  <button type="button" className="cc-btn" onClick={() => setEditing("new")}>
                    {addLabel}
                  </button>
                ) : null}
                {extra}
              </GridButtons>
            ) : undefined
          }
        />
      </LoadState>
      {editing && records.data ? (
        <RecordDialog
          title={dialogTitle ?? addLabel ?? label}
          fields={preset ? fields.filter((field) => !(field.name in preset)) : fields}
          options={options}
          record={editing === "new" ? null : editing}
          busy={action.busy}
          onClose={() => setEditing(null)}
          onSave={(entered, active) => {
            const values = { ...entered, ...preset };
            void action.run(
              () =>
                editing === "new"
                  ? addRecord(tenantId, owner, listKey, { values, active })
                  : saveRecord(tenantId, owner, listKey, editing.id, { values, active }),
              "Saved successfully.",
              { refresh: [key], after: () => setEditing(null) },
            );
          }}
        />
      ) : null}
    </>
  );
}

/** The add / edit dialog: one control per field, in the list's order. */
export function RecordDialog({
  title,
  fields,
  options = {},
  record,
  busy,
  onClose,
  onSave,
  hideActive = false,
}: {
  title: string;
  fields: SetupField[];
  options?: Record<string, Option[]>;
  record: SetupRecord | null;
  busy: boolean;
  onClose: () => void;
  onSave: (values: Record<string, RecordValue>, active: boolean) => void;
  hideActive?: boolean;
}) {
  const [values, setValues] = useState<Record<string, RecordValue>>(() => ({ ...(record?.values ?? {}) }));
  const [active, setActive] = useState(record?.active ?? true);
  const [errors, setErrors] = useState<Record<string, string>>({});

  const save = () => {
    const found: Record<string, string> = {};
    for (const field of fields) {
      const value = values[field.name];
      if (field.required && (value === undefined || value === null || value === "" || (Array.isArray(value) && !value.length)))
        found[field.name] = `${field.label} is Required`;
    }
    setErrors(found);
    if (Object.keys(found).length) return;
    onSave(values, active);
  };

  return (
    <Dialog
      title={title}
      width={720}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={busy} onClick={save}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <FormGrid>
        {fields.map((field) => (
          <RecordField
            key={field.name}
            field={field}
            value={values[field.name]}
            options={options[field.name]}
            error={errors[field.name]}
            onChange={(value) => setValues({ ...values, [field.name]: value })}
          />
        ))}
        {hideActive ? null : <Checkbox label="Active" checked={active} onChange={(event) => setActive(event.target.checked)} />}
      </FormGrid>
    </Dialog>
  );
}

/** One field's control, by the kind the API gives it. */
export function RecordField({
  field,
  value,
  options,
  error,
  disabled,
  onChange,
}: {
  field: SetupField;
  value: RecordValue | undefined;
  options?: Option[];
  error?: string;
  disabled?: boolean;
  onChange: (value: RecordValue) => void;
}) {
  const choices = options ?? field.choices.map((choice) => ({ value: choice, label: choice }));
  const text = value === null || value === undefined ? "" : String(value);
  switch (field.kind) {
    case "bool":
      return <Checkbox label={field.label} checked={value === true} disabled={disabled} onChange={(event) => onChange(event.target.checked)} />;
    case "choice":
      return choices.length || field.choices.length || options ? (
        <SelectField
          label={field.label}
          required={field.required}
          placeholder="Select"
          options={choices}
          value={text}
          error={error}
          disabled={disabled}
          onChange={(event) => onChange(event.target.value)}
        />
      ) : (
        <TextField label={field.label} required={field.required} value={text} error={error} disabled={disabled} maxLength={field.max_length} onChange={(event) => onChange(event.target.value)} />
      );
    case "choices": {
      const chosen = Array.isArray(value) ? value : [];
      if (!choices.length)
        return (
          <TextField
            label={field.label}
            required={field.required}
            hint="Separate values with commas"
            value={chosen.join(", ")}
            error={error}
            disabled={disabled}
            onChange={(event) => onChange(event.target.value.split(",").map((item) => item.trim()).filter(Boolean))}
          />
        );
      return (
        <fieldset className="ca-admin-choices" aria-label={field.label}>
          <legend>
            {field.label}
            {field.required ? " *" : ""}
          </legend>
          {choices.map((choice) => (
            <Checkbox
              key={choice.value}
              label={choice.label}
              checked={chosen.includes(choice.value)}
              disabled={disabled}
              onChange={(event) => onChange(event.target.checked ? [...chosen, choice.value] : chosen.filter((item) => item !== choice.value))}
            />
          ))}
          {error ? <span className="cc-field-error">{error}</span> : null}
        </fieldset>
      );
    }
    case "long_text":
      return <TextArea label={field.label} required={field.required} value={text} error={error} disabled={disabled} maxLength={field.max_length} onChange={(event) => onChange(event.target.value)} />;
    case "number":
      return (
        <TextField
          label={field.label}
          required={field.required}
          type="number"
          min={field.minimum ?? undefined}
          max={field.maximum ?? undefined}
          value={text}
          error={error}
          disabled={disabled}
          onChange={(event) => onChange(event.target.value === "" ? null : Number(event.target.value))}
        />
      );
    case "date":
    case "time":
    case "email":
      return <TextField label={field.label} required={field.required} type={field.kind} value={text} error={error} disabled={disabled} onChange={(event) => onChange(event.target.value)} />;
    default:
      return <TextField label={field.label} required={field.required} value={text} error={error} disabled={disabled} maxLength={field.max_length} onChange={(event) => onChange(event.target.value)} />;
  }
}

/** A list that holds one row of settings (or one row per other record): the row and a save. */
export function useRecordRow(owner: string, listKey: string, match?: { field: string; value: string }) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const key = recordsKey(tenantId, owner, listKey);
  const records = useQuery({ queryKey: key, queryFn: () => fetchRecords(tenantId, owner, listKey) });
  const rows = records.data?.records ?? [];
  const row = match ? rows.find((item) => String(item.values[match.field] ?? "") === match.value) : rows[0];
  const save = (values: Record<string, RecordValue>, success = "Saved successfully.") =>
    action.run(
      () => {
        const full = match ? { ...values, [match.field]: match.value } : values;
        return row ? saveRecord(tenantId, owner, listKey, row.id, { values: { ...row.values, ...full }, active: row.active }) : addRecord(tenantId, owner, listKey, { values: full });
      },
      success,
      { refresh: [key] },
    );
  return { records, row, save, busy: action.busy };
}

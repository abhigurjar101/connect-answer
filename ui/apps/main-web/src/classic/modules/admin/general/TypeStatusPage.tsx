import {
  getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet,
  resetReferenceListApiV1TenantsTenantIdReferenceListsOwnerKeyDelete,
  saveReferenceListApiV1TenantsTenantIdReferenceListsOwnerKeyPut,
  type ReferenceList,
  type ReferenceOption,
} from "@connect/api-contracts";
import { useQuery } from "@tanstack/react-query";
import { ChevronDown, ChevronRight } from "lucide-react";
import { useState } from "react";

import { putRecord, recordBy, recordText } from "../../../../features/reference/records";
import { guarded } from "../../../../lib/access";
import {
  Checkbox,
  DataGrid,
  Dialog,
  FormGrid,
  LoadState,
  Tabs,
  TextField,
  useClassicAccess,
  useConfirm,
  type GridColumn,
} from "../../../components";
import "../admin.css";
import { GridButtons, activeLabel, useAdminAction, useTenantId, words } from "../shared";
import { recordsKey, useRecords } from "../other/RecordGrid";

/**
 * The old "Type & Status" page: two tabs, "Type" and "Status", each a searchable list of
 * configuration groups that expand into their values (Status, Description, Code). The new
 * API keeps these as the reference module's lists of values; a list whose key names a
 * status goes under "Status", the rest under "Type". A status's Additional Info is a setup
 * record keyed by the list and the code.
 */

export const listsKey = (tenantId: string) => ["classic", "admin", "reference-lists", tenantId];

export const fetchLists = (tenantId: string) =>
  getReferenceListsAllApiV1TenantsTenantIdReferenceListsGet(tenantId).then((found) => found.lists);

const saveList = (tenantId: string, list: ReferenceList, options: ReferenceOption[]) =>
  guarded("reference.lists.change", "changing lists", () =>
    saveReferenceListApiV1TenantsTenantIdReferenceListsOwnerKeyPut(tenantId, list.owner, list.key, { options }),
  );

const resetList = (tenantId: string, list: ReferenceList) =>
  guarded("reference.lists.change", "resetting lists", () =>
    resetReferenceListApiV1TenantsTenantIdReferenceListsOwnerKeyDelete(tenantId, list.owner, list.key),
  );

export const isStatusList = (list: ReferenceList) => /status/i.test(list.key) || /status/i.test(list.label);

export function TypeStatusPage() {
  return (
    <div className="ca-admin-page">
      <Tabs
        label="Type & Status"
        items={[
          { id: "type", label: "Type", content: <ListGroups kind="type" /> },
          { id: "status", label: "Status", content: <ListGroups kind="status" /> },
        ]}
      />
    </div>
  );
}

function ListGroups({ kind }: { kind: "type" | "status" }) {
  const tenantId = useTenantId();
  const lists = useQuery({ queryKey: listsKey(tenantId), queryFn: () => fetchLists(tenantId) });
  const [search, setSearch] = useState("");
  const [open, setOpen] = useState<Set<string>>(new Set());
  const id = (list: ReferenceList) => `${list.owner}/${list.key}`;
  const shown = (lists.data ?? [])
    .filter((list) => (kind === "status" ? isStatusList(list) : !isStatusList(list)))
    .filter((list) => {
      const needle = search.trim().toLowerCase();
      if (!needle) return true;
      return (
        (list.label || list.key).toLowerCase().includes(needle) ||
        list.options.some((option) => option.label.toLowerCase().includes(needle))
      );
    });

  return (
    <LoadState loading={lists.isPending} error={lists.error} onRetry={() => void lists.refetch()}>
      <GridButtons>
        <TextField label="Search" value={search} onChange={(event) => setSearch(event.target.value)} />
        <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setOpen(new Set(shown.map(id)))}>
          Expand All
        </button>
        <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setOpen(new Set())}>
          Collapse All
        </button>
      </GridButtons>
      {shown.length === 0 ? <p className="cc-grid-empty">No Rows To Show</p> : null}
      {shown.map((list) => {
        const isOpen = open.has(id(list));
        return (
          <section key={id(list)} className="cc-card" aria-label={list.label || words(list.key)}>
            <button
              type="button"
              className="cc-card-head ca-admin-link"
              aria-expanded={isOpen}
              style={{ width: "100%", textDecoration: "none", color: "inherit" }}
              onClick={() =>
                setOpen((before) => {
                  const next = new Set(before);
                  if (next.has(id(list))) next.delete(id(list));
                  else next.add(id(list));
                  return next;
                })
              }
            >
              {isOpen ? <ChevronDown size={16} aria-hidden /> : <ChevronRight size={16} aria-hidden />}
              <span>{list.label || words(list.key)}</span>
              <span style={{ marginLeft: "auto", fontWeight: 400 }}>{words(list.owner)}</span>
            </button>
            {isOpen ? (
              <div className="cc-card-body">
                <ListValues list={list} kind={kind} />
              </div>
            ) : null}
          </section>
        );
      })}
    </LoadState>
  );
}

interface Editing {
  index: number | null;
  option: ReferenceOption;
}

function ListValues({ list, kind }: { list: ReferenceList; kind: "type" | "status" }) {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const confirm = useConfirm();
  const action = useAdminAction();
  const [editing, setEditing] = useState<Editing | null>(null);
  const canChange = list.editable && access.canWrite("reference.lists.change");
  const rows = list.options.map((option, index) => ({ ...option, index }));
  const infos = useRecords("reference", "status_info");
  const ref = (code: string) => `${list.owner}/${list.key}/${code}`;
  const infoOf = (code: string) => recordBy(infos.data?.records, "status_ref", ref(code));

  const columns: GridColumn<(typeof rows)[number]>[] = [
    {
      id: "status",
      header: "Status",
      value: (row) => activeLabel(row.active),
      filter: { options: [{ value: "Active", label: "Active" }, { value: "Inactive", label: "Inactive" }] },
    },
    { id: "label", header: "Description" },
    ...(kind === "status" ? [{ id: "additional", header: "Additional Info", value: (row) => recordText(infoOf(row.code)?.values.info) } as GridColumn<(typeof rows)[number]>] : []),
    { id: "code", header: "Code" },
  ];

  const save = (options: ReferenceOption[], info?: { code: string; text: string }) =>
    action.run(
      async () => {
        await saveList(tenantId, list, options);
        if (info) {
          const existing = infoOf(info.code);
          if (existing || info.text) await putRecord(tenantId, "reference", "status_info", existing, { values: { status_ref: ref(info.code), info: info.text } });
        }
      },
      "Saved successfully.",
      { refresh: [listsKey(tenantId), recordsKey(tenantId, "reference", "status_info")], after: () => setEditing(null) },
    );

  return (
    <>
      <DataGrid
        label={list.label || words(list.key)}
        columns={columns}
        rows={rows}
        rowKey={(row) => `${row.index}`}
        onRowClick={canChange ? (row) => setEditing({ index: row.index, option: { ...row } }) : undefined}
        defaultPageSize={10}
        toolbar={
          canChange ? (
            <GridButtons>
              <button
                type="button"
                className="cc-btn"
                onClick={() => setEditing({ index: null, option: { code: "", label: "", active: true } })}
              >
                Add {kind === "status" ? "Status" : "Type"}
              </button>
              {list.changed ? (
                <button
                  type="button"
                  className="cc-btn cc-btn-stroked"
                  disabled={action.busy}
                  onClick={async () => {
                    if (await confirm({ message: "Go back to the values this list starts with?" }))
                      void action.run(() => resetList(tenantId, list), "Saved successfully.", { refresh: [listsKey(tenantId)] });
                  }}
                >
                  Reset
                </button>
              ) : null}
            </GridButtons>
          ) : undefined
        }
      />
      {editing ? (
        <OptionDialog
          kind={kind}
          editing={editing}
          info={recordText(infoOf(editing.option.code)?.values.info)}
          busy={action.busy}
          onClose={() => setEditing(null)}
          onSave={(option, info) => {
            const options = [...list.options];
            if (editing.index === null) options.push(option);
            else options[editing.index] = option;
            void save(options, kind === "status" ? { code: option.code, text: info } : undefined);
          }}
        />
      ) : null}
    </>
  );
}

function OptionDialog({
  kind,
  editing,
  info: initialInfo,
  busy,
  onClose,
  onSave,
}: {
  kind: "type" | "status";
  editing: Editing;
  info: string;
  busy: boolean;
  onClose: () => void;
  onSave: (option: ReferenceOption, info: string) => void;
}) {
  const [option, setOption] = useState(editing.option);
  const [info, setInfo] = useState(initialInfo);
  const [error, setError] = useState("");
  const noun = kind === "status" ? "Status" : "Type";
  return (
    <Dialog
      title={`${editing.index === null ? "Add" : "Edit"} ${noun}`}
      onClose={onClose}
      actions={
        <>
          <button
            type="button"
            className="cc-btn"
            disabled={busy}
            onClick={() => {
              if (!option.label.trim()) return setError("Description is Required");
              onSave({ ...option, code: option.code.trim() || option.label.trim().toLowerCase().replace(/\s+/g, "_") }, info.trim());
            }}
          >
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <FormGrid>
        <TextField
          label="Description"
          required
          value={option.label}
          error={error}
          onChange={(event) => setOption({ ...option, label: event.target.value })}
        />
        <TextField
          label="Code"
          value={option.code}
          disabled={editing.index !== null}
          onChange={(event) => setOption({ ...option, code: event.target.value })}
        />
        {kind === "status" ? <TextField label="Additional Info" maxLength={500} value={info} onChange={(event) => setInfo(event.target.value)} /> : null}
        <Checkbox
          label="Active"
          checked={option.active !== false}
          onChange={(event) => setOption({ ...option, active: event.target.checked })}
        />
      </FormGrid>
    </Dialog>
  );
}

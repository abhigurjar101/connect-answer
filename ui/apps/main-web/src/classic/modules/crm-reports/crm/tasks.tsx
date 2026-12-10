import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import type { Account } from "../../../../features/crm/api";
import {
  fetchTaskDetails,
  saveTaskDetails,
} from "../../../../features/crm/detailsApi";
import {
  addTaskComment,
  fetchOpportunities,
  fetchTaskComments,
} from "../../../../features/crm/opportunityApi";
import {
  downloadDocument,
  fetchDocuments,
  readBase64,
  saveFile,
  UPLOAD_LIMIT,
  UPLOAD_TYPES,
  uploadDocument,
} from "../../../../features/documents/api";
import {
  assignTask,
  cancelTask,
  completeTask,
  fetchTasks,
  PRIORITY,
  reopenTask,
  saveTask,
  TASK_STATUS,
  type Priority,
  type WorkTask,
} from "../../../../features/workqueue/api";
import { messageOf } from "../../../../lib/api";
import {
  Card,
  DataGrid,
  DateField,
  Dialog,
  FileUpload,
  FormGrid,
  SelectField,
  StatusChip,
  TextArea,
  TextField,
  useClassicAccess,
  useClassicToast,
  type GridColumn,
} from "../../../components";
import { dateText, dateTimeText, useAllAccounts, useMembers } from "../shared";

/** CRM tasks: the work queue's tasks on CRM accounts (record type `crm_account`). */
export const ACCOUNT_RECORD = "crm_account";

export const PRIORITY_OPTIONS = (Object.keys(PRIORITY) as Priority[]).map(
  (value) => ({ value, label: PRIORITY[value] }),
);
export const STATUS_OPTIONS = Object.entries(TASK_STATUS).map(
  ([value, label]) => ({ value, label }),
);

export interface TaskRow extends WorkTask {
  account?: Account;
}

/** The old task grid: Task, Facility Name, Doctor Name, Opportunity, Start Date, End Date,
 *  Status, Primary Marketing, Assigned To, Created By, Action. */
export function taskColumns(
  name: (id: string | null | undefined) => string,
  onEdit: ((row: TaskRow) => void) | null,
  showAssigned: boolean,
): GridColumn<TaskRow>[] {
  const columns: GridColumn<TaskRow>[] = [
    { id: "title", header: "Task" },
    {
      id: "facility",
      header: "Facility Name",
      value: (row) =>
        row.account?.directory_kind === "place" ? row.account.name : "",
    },
    {
      id: "doctor",
      header: "Doctor Name",
      value: (row) =>
        row.account?.directory_kind === "person" ? row.account.name : "",
    },
    {
      id: "opportunity",
      header: "Opportunity",
      value: () => "",
      sortable: false,
      filter: false,
      hidden: true,
    },
    {
      id: "start",
      header: "Start Date",
      value: (row) => row.created_at.slice(0, 10),
      cell: (row) => dateText(row.created_at),
      width: 110,
    },
    {
      id: "due_on",
      header: "End Date",
      cell: (row) => dateText(row.due_on),
      width: 110,
    },
    {
      id: "status",
      header: "Status",
      width: 110,
      value: (row) =>
        row.overdue && row.status === "open"
          ? "Overdue"
          : (TASK_STATUS[row.status] ?? row.status),
      cell: (row) => (
        <StatusChip
          status={row.overdue && row.status === "open" ? "overdue" : row.status}
        />
      ),
    },
    {
      id: "rep",
      header: "Primary Marketing",
      value: (row) => name(row.account?.owner_user_id),
    },
  ];
  if (showAssigned)
    columns.push({
      id: "assigned",
      header: "Assigned To",
      value: (row) => name(row.assigned_to),
    });
  columns.push({
    id: "created_by",
    header: "Created By",
    value: (row) => name(row.created_by),
  });
  if (onEdit) {
    columns.push({
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      width: 80,
      cell: (row) => (
        <button type="button" className="cr-link" onClick={() => onEdit(row)}>
          Edit
        </button>
      ),
    });
  }
  return columns;
}

/** A grid of CRM tasks: mine or everyone's, open or completed, for one account or all. */
export function TaskGrid({
  view,
  status,
  accountId,
  showAssigned = true,
  label,
}: {
  view: "mine" | "all";
  status: "open" | "done";
  accountId?: string;
  showAssigned?: boolean;
  label: string;
}) {
  const { tenant } = useWorkspace();
  const members = useMembers();
  const accounts = useAllAccounts();
  const access = useClassicAccess();
  const [editing, setEditing] = useState<TaskRow | null>(null);
  const tasks = useQuery({
    queryKey: [
      "classic",
      "crm-reports",
      "tasks",
      tenant.id,
      view,
      status,
      accountId ?? "",
    ],
    retry: false,
    queryFn: () =>
      fetchTasks(tenant.id, {
        view,
        status,
        record_type: ACCOUNT_RECORD,
        ...(accountId ? { record_id: accountId } : {}),
        limit: 200,
      }),
  });
  const byId = new Map(
    (accounts.data?.rows ?? []).map((account) => [account.id, account]),
  );
  const rows: TaskRow[] = (tasks.data?.rows ?? []).map((task) => ({
    ...task,
    account: byId.get(task.record_id),
  }));
  const canChange = access.canWrite("workqueue.change");

  return (
    <>
      <DataGrid
        label={label}
        columns={taskColumns(
          members.name,
          canChange ? setEditing : null,
          showAssigned,
        )}
        rows={rows}
        rowKey={(row) => row.id}
        loading={tasks.isPending}
        error={tasks.error ? messageOf(tasks.error) : undefined}
        emptyText="No tasks."
        exportName={label.replace(/\s+/g, "-").toLowerCase()}
      />
      {editing ? (
        <TaskDialog task={editing} onClose={() => setEditing(null)} />
      ) : null}
    </>
  );
}

/** The old task form, opened from a task's Edit: Task, Opportunity, Start Date, End Date,
 *  Status, Priority, Primary Marketing Rep, Assign To, Description; then Comments and
 *  Documents. */
export function TaskDialog({
  task,
  onClose,
}: {
  task: TaskRow;
  onClose: () => void;
}) {
  const { tenant } = useWorkspace();
  const client = useQueryClient();
  const toast = useClassicToast();
  const members = useMembers();
  const [title, setTitle] = useState(task.title);
  const [due, setDue] = useState(task.due_on ?? "");
  const [priority, setPriority] = useState<Priority>(
    (task.priority as Priority) || "normal",
  );
  const [assignee, setAssignee] = useState(task.assigned_to ?? "");
  const [status, setStatus] = useState(task.status);
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const accountId = task.account?.id ?? task.record_id;
  const saved = useTaskExtras(accountId, task.id);
  const [extras, setExtras] = useState<TaskExtras>(NO_EXTRAS);
  useEffect(() => {
    if (saved.data) setExtras((state) => ({ ...state, ...saved.data }));
  }, [saved.data]);

  const needsReason =
    status !== task.status &&
    (status === "cancelled" || task.status !== "open");

  const save = async () => {
    if (!title.trim()) {
      setError("Task is required.");
      return;
    }
    if (needsReason && !reason.trim()) {
      setError("Reason is required.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      await saveTask(tenant.id, task.id, {
        title: title.trim(),
        ...(due ? { due_on: due } : {}),
        priority,
      });
      if ((assignee || null) !== task.assigned_to)
        await assignTask(tenant.id, task.id, assignee || null);
      if (status !== task.status) {
        if (status === "done") await completeTask(tenant.id, task.id);
        else if (status === "cancelled")
          await cancelTask(tenant.id, task.id, reason.trim());
        else await reopenTask(tenant.id, task.id, reason.trim());
      }
      await saveTaskExtras(tenant.id, accountId, task.id, extras, saved.data);
      await client.invalidateQueries({
        queryKey: ["classic", "crm-reports"],
      });
      toast.success("Task updated successfully.");
      onClose();
    } catch (failure) {
      setError(messageOf(failure));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      title="Edit Task"
      width={900}
      onClose={onClose}
      actions={
        <>
          <button
            type="button"
            className="cc-btn cc-btn-stroked"
            onClick={onClose}
          >
            Cancel
          </button>
          <button
            type="button"
            className="cc-btn cr-btn-green"
            disabled={busy}
            onClick={() => void save()}
          >
            Update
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
        <TextField
          label="Task"
          required
          value={title}
          onChange={(event) => setTitle(event.target.value)}
        />
        <TextField
          label={
            task.account?.directory_kind === "place"
              ? "Facility Name"
              : "Doctor Name"
          }
          value={task.account?.name ?? ""}
          disabled
        />
        <TaskOpportunityFields
          accountId={accountId}
          value={extras}
          onChange={setExtras}
        />
        <DateField
          label="End Date"
          value={due}
          onChange={(event) => setDue(event.target.value)}
        />
        <SelectField
          label="Status"
          required
          options={STATUS_OPTIONS}
          value={status}
          onChange={(event) => setStatus(event.target.value)}
        />
        <SelectField
          label="Priority"
          required
          options={PRIORITY_OPTIONS}
          value={priority}
          onChange={(event) => setPriority(event.target.value as Priority)}
        />
        <TextField
          label="Primary Marketing Rep"
          value={members.name(task.account?.owner_user_id)}
          disabled
        />
        <SelectField
          label="Assign To"
          placeholder="Select"
          options={members.options}
          value={assignee}
          onChange={(event) => setAssignee(event.target.value)}
        />
        {needsReason ? (
          <TextArea
            label="Reason"
            required
            rows={1}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
          />
        ) : null}
        <TextArea
          label="Description"
          rows={1}
          value={extras.description}
          onChange={(event) =>
            setExtras({ ...extras, description: event.target.value })
          }
        />
      </FormGrid>
      <TaskComments
        accountId={accountId}
        taskId={task.id}
        value={extras}
        onChange={setExtras}
      />
      <TaskDocuments taskId={task.id} value={extras} onChange={setExtras} />
    </Dialog>
  );
}

/* ---------- a CRM task's opportunity, start date, description, comments and documents ---------- */

/** How a CRM task's documents are filed in `documents`. */
export const TASK_DOCUMENTS = "crm_task";
/** The kind a task's document is filed as ("Other" in the document type list). */
const TASK_DOCUMENT_KIND = "OT";

export interface TaskExtras {
  opportunity: string;
  start: string;
  description: string;
  comment: string;
  files: File[];
}

export const NO_EXTRAS: TaskExtras = {
  opportunity: "",
  start: "",
  description: "",
  comment: "",
  files: [],
};

/** The referral source's opportunities, for a task's Opportunity. */
export function useAccountOpportunities(accountId: string) {
  const { tenant } = useWorkspace();
  const found = useQuery({
    queryKey: [
      "classic",
      "crm-reports",
      "account-opportunities",
      tenant.id,
      accountId,
    ],
    enabled: Boolean(accountId),
    retry: false,
    queryFn: () =>
      fetchOpportunities(tenant.id, {
        account_id: accountId,
        limit: 200,
      }).catch(() => ({ rows: [], total: 0 })),
  });
  return (found.data?.rows ?? []).map((row) => ({
    value: row.id,
    label: row.name,
  }));
}

/** Opportunity and Start Date, for the task form's grid. */
export function TaskOpportunityFields({
  accountId,
  value,
  onChange,
  disabled,
}: {
  accountId: string;
  value: TaskExtras;
  onChange: (next: TaskExtras) => void;
  disabled?: boolean;
}) {
  const options = useAccountOpportunities(accountId);
  return (
    <>
      <SelectField
        label="Opportunity"
        placeholder="Select"
        options={options}
        disabled={disabled || !accountId}
        value={value.opportunity}
        onChange={(event) =>
          onChange({ ...value, opportunity: event.target.value })
        }
      />
      <DateField
        label="Start Date"
        disabled={disabled}
        value={value.start}
        onChange={(event) => onChange({ ...value, start: event.target.value })}
      />
    </>
  );
}

/** The task's comments so far (when it exists) and a new one. */
export function TaskComments({
  accountId,
  taskId,
  value,
  onChange,
}: {
  accountId: string;
  taskId?: string;
  value: TaskExtras;
  onChange: (next: TaskExtras) => void;
}) {
  const { tenant } = useWorkspace();
  const members = useMembers();
  const comments = useQuery({
    queryKey: [
      "classic",
      "crm-reports",
      "task-comments",
      tenant.id,
      taskId ?? "",
    ],
    enabled: Boolean(taskId && accountId),
    retry: false,
    queryFn: () => fetchTaskComments(tenant.id, accountId, taskId!),
  });
  const rows = comments.data ?? [];
  return (
    <Card title="Comments">
      {rows.length ? (
        <ul className="cr-comments" aria-label="Comments">
          {rows.map((comment) => (
            <li key={comment.id}>
              <b>{members.name(comment.by)}</b>{" "}
              <span className="cr-mail-item-time">
                {dateTimeText(comment.at)}
              </span>
              <div>{comment.text}</div>
            </li>
          ))}
        </ul>
      ) : null}
      <TextArea
        label="Comment"
        rows={1}
        value={value.comment}
        onChange={(event) => onChange({ ...value, comment: event.target.value })}
      />
    </Card>
  );
}

/** The task's documents (when it exists) and the files to add. */
export function TaskDocuments({
  taskId,
  value,
  onChange,
}: {
  taskId?: string;
  value: TaskExtras;
  onChange: (next: TaskExtras) => void;
}) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const documents = useQuery({
    queryKey: [
      "classic",
      "crm-reports",
      "task-documents",
      tenant.id,
      taskId ?? "",
    ],
    enabled: Boolean(taskId),
    retry: false,
    queryFn: () =>
      fetchDocuments(tenant.id, {
        owner_type: TASK_DOCUMENTS,
        owner_id: taskId!,
        limit: 100,
      }),
  });
  const rows = documents.data?.rows ?? [];
  return (
    <Card title={`Documents (${rows.length})`}>
      {rows.length ? (
        <ul className="cr-comments" aria-label="Documents">
          {rows.map((document) => (
            <li key={document.id}>
              <button
                type="button"
                className="cr-link"
                onClick={() =>
                  void downloadDocument(tenant.id, document.id)
                    .then(saveFile)
                    .catch((failure: unknown) =>
                      toast.error(messageOf(failure)),
                    )
                }
              >
                {document.title}
              </button>{" "}
              <span className="cr-mail-item-time">
                {dateText(document.received_at)}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
      <FileUpload
        label="Upload document"
        accept={UPLOAD_TYPES.join(",")}
        maxMb={UPLOAD_LIMIT / 1024 / 1024}
        onFiles={(files) => onChange({ ...value, files })}
      />
    </Card>
  );
}

type SavedExtras = Pick<TaskExtras, "opportunity" | "start" | "description">;

/** Keep the task's details and add its comment and documents. */
export async function saveTaskExtras(
  tenantId: string,
  accountId: string,
  taskId: string,
  value: TaskExtras,
  had?: SavedExtras,
) {
  const description = value.description.trim();
  const changed = had
    ? had.opportunity !== value.opportunity ||
      had.start !== value.start ||
      had.description !== description
    : Boolean(value.opportunity || value.start || description);
  if (changed)
    await saveTaskDetails(tenantId, accountId, taskId, {
      opportunity_id: value.opportunity || null,
      start_on: value.start || null,
      description,
    });
  if (value.comment.trim())
    await addTaskComment(tenantId, accountId, taskId, value.comment.trim());
  for (const file of value.files) {
    await uploadDocument(tenantId, {
      owner_type: TASK_DOCUMENTS,
      owner_id: taskId,
      kind: TASK_DOCUMENT_KIND,
      title: file.name,
      content_type: file.type || "application/octet-stream",
      data: await readBase64(file),
    });
  }
}

/** A task's saved details, as the form's starting values. */
export function useTaskExtras(accountId: string, taskId: string) {
  const { tenant } = useWorkspace();
  return useQuery({
    queryKey: ["classic", "crm-reports", "task-details", tenant.id, taskId],
    enabled: Boolean(accountId && taskId),
    retry: false,
    queryFn: async (): Promise<SavedExtras> => {
      const found = await fetchTaskDetails(tenant.id, accountId, taskId);
      return {
        opportunity: found.opportunity_id ?? "",
        start: found.start_on ?? "",
        description: found.description,
      };
    },
  });
}

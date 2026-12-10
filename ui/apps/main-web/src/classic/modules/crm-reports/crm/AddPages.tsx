import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import {
  APPROVAL,
  fetchOpportunity,
} from "../../../../features/crm/opportunityApi";
import { addTask, type Priority } from "../../../../features/workqueue/api";
import { messageOf } from "../../../../lib/api";
import {
  DateField,
  FormGrid,
  LoadState,
  SelectField,
  TextArea,
  TextField,
  useClassicAccess,
  useClassicHeader,
  useClassicToast,
} from "../../../components";
import { CRM, Panel, useAllAccounts, useMembers } from "../shared";
import {
  addWithDetails,
  formOf,
  OpportunityFields,
  opportunityErrors,
  saveWithDetails,
  SubmitButton,
  useLoadedForm,
  useOpportunityDetails,
  type OpportunityFormValue,
} from "./opportunities";
import {
  ACCOUNT_RECORD,
  NO_EXTRAS,
  PRIORITY_OPTIONS,
  saveTaskExtras,
  TaskComments,
  TaskDocuments,
  TaskOpportunityFields,
  type TaskExtras,
} from "./tasks";

/** Add Task, Add Opportunity and an opportunity's own page, opened from the CRM "Create"
 *  menu, a referral source or a grid. */

type By = "person" | "place";

function CreateBy({
  by,
  onChange,
  hidden,
}: {
  by: By;
  onChange: (by: By) => void;
  hidden: boolean;
}) {
  if (hidden) return null;
  return (
    <div className="cr-radios" role="radiogroup" aria-label="Create by">
      <label>
        <input
          type="radio"
          name="create-by"
          checked={by === "person"}
          onChange={() => onChange("person")}
        />{" "}
        Create By Doctor
      </label>
      <label>
        <input
          type="radio"
          name="create-by"
          checked={by === "place"}
          onChange={() => onChange("place")}
        />{" "}
        Create By Facility
      </label>
    </div>
  );
}

/** The referral source picked (or fixed by `?account=`), with the choices for the radio. */
function useSourcePick() {
  const [params] = useSearchParams();
  const fixed = params.get("account") ?? "";
  const accounts = useAllAccounts();
  const all = accounts.data?.rows ?? [];
  const fixedAccount = all.find((account) => account.id === fixed);
  const [by, setBy] = useState<By>("person");
  const [picked, setPicked] = useState("");
  const kind = fixedAccount?.directory_kind ?? by;
  const choices = all
    .filter((account) => account.directory_kind === kind)
    .map((account) => ({ value: account.id, label: account.name }));
  const accountId = fixed || picked;
  const account = all.find((item) => item.id === accountId);
  return {
    fixed: Boolean(fixed),
    kind,
    by,
    setBy: (next: By) => {
      setBy(next);
      setPicked("");
    },
    accountId,
    account,
    choices,
    setPicked,
  };
}

export function AddTaskPage() {
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const client = useQueryClient();
  const toast = useClassicToast();
  const members = useMembers();
  const access = useClassicAccess();
  const source = useSourcePick();
  const [title, setTitle] = useState("");
  const [due, setDue] = useState("");
  const [priority, setPriority] = useState<Priority>("normal");
  const [assignee, setAssignee] = useState("");
  const [extras, setExtras] = useState<TaskExtras>(NO_EXTRAS);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [failure, setFailure] = useState("");
  const [busy, setBusy] = useState(false);
  const sourceLabel =
    source.kind === "person" ? "Doctor Name" : "Facility Name";

  const save = async () => {
    const found: Record<string, string> = {};
    if (!title.trim()) found.title = "Task is required.";
    if (!source.accountId) found.source = `${sourceLabel} is required.`;
    if (due && extras.start && due < extras.start)
      found.due = "End Date must be on or after Start Date.";
    setErrors(found);
    if (Object.keys(found).length) return;
    setBusy(true);
    setFailure("");
    try {
      const added = await addTask(tenant.id, {
        title: title.trim(),
        record_type: ACCOUNT_RECORD,
        record_id: source.accountId,
        ...(due ? { due_on: due } : {}),
        priority,
        assigned_to: assignee || null,
      });
      try {
        await saveTaskExtras(tenant.id, source.accountId, added.id, extras);
      } catch (error) {
        toast.error(`The task was saved, but not all of it: ${messageOf(error)}`);
      }
      await client.invalidateQueries({ queryKey: ["classic", "crm-reports"] });
      toast.success("Task saved successfully.");
      void navigate(`${CRM}/accounts/${source.accountId}`);
    } catch (error) {
      setFailure(messageOf(error));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form
      noValidate
      aria-label="Add Task"
      onSubmit={(event) => {
        event.preventDefault();
        void save();
      }}
    >
      <Panel>
        {failure ? (
          <div className="cc-alert" data-tone="error" role="alert">
            {failure}
          </div>
        ) : null}
        <CreateBy
          by={source.by}
          onChange={source.setBy}
          hidden={source.fixed}
        />
        <FormGrid>
          <TextField
            label="Task"
            required
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            error={errors.title}
          />
          <SelectField
            label={sourceLabel}
            required
            placeholder="Select"
            disabled={source.fixed}
            options={source.choices}
            value={source.accountId}
            onChange={(event) => {
              source.setPicked(event.target.value);
              setExtras({ ...extras, opportunity: "" });
            }}
            error={errors.source}
          />
          <TaskOpportunityFields
            accountId={source.accountId}
            value={extras}
            onChange={setExtras}
          />
          <DateField
            label="End Date"
            min={extras.start || undefined}
            value={due}
            onChange={(event) => setDue(event.target.value)}
            error={errors.due}
          />
          <SelectField
            label="Status"
            options={[{ value: "open", label: "Open" }]}
            value="open"
            disabled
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
            value={members.name(source.account?.owner_user_id)}
            disabled
          />
          <SelectField
            label="Assign To"
            placeholder="Select"
            options={members.options}
            value={assignee}
            onChange={(event) => setAssignee(event.target.value)}
          />
          <TextArea
            label="Description"
            rows={1}
            value={extras.description}
            onChange={(event) =>
              setExtras({ ...extras, description: event.target.value })
            }
          />
        </FormGrid>
      </Panel>
      <TaskComments
        accountId={source.accountId}
        value={extras}
        onChange={setExtras}
      />
      <TaskDocuments value={extras} onChange={setExtras} />
      <div className="cr-footer-buttons">
        <button
          type="submit"
          className="cc-btn cr-btn-green"
          disabled={busy || !access.canWrite("workqueue.change")}
        >
          Save
        </button>
      </div>
    </form>
  );
}

/** The account and its kind, for the opportunity form's Doctor Name / Facility Name. */
function SourceFields({
  source,
  error,
}: {
  source: ReturnType<typeof useSourcePick>;
  error?: string;
}) {
  return (
    <FormGrid>
      {source.kind === "person" ? (
        <SelectField
          label="Doctor Name"
          required
          disabled={source.fixed}
          options={source.choices}
          value={source.accountId}
          onChange={(event) => source.setPicked(event.target.value)}
          placeholder="Select"
          error={error}
        />
      ) : null}
      <SelectField
        label="Facility Name"
        required={source.kind === "place"}
        disabled={source.fixed || source.kind === "person"}
        options={source.kind === "place" ? source.choices : []}
        value={source.kind === "place" ? source.accountId : ""}
        onChange={(event) => source.setPicked(event.target.value)}
        placeholder="Select"
        error={source.kind === "place" ? error : undefined}
      />
    </FormGrid>
  );
}

/** The old Add Opportunity form: saved on the referral source with its details. */
export function AddOpportunityPage() {
  const { tenant } = useWorkspace();
  const navigate = useNavigate();
  const client = useQueryClient();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const source = useSourcePick();
  const [value, setValue] = useState<OpportunityFormValue>(() => formOf());
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [failure, setFailure] = useState("");
  const [busy, setBusy] = useState(false);
  const canChange = access.canWrite("crm.change");

  const save = async () => {
    const found = opportunityErrors(value);
    if (!source.accountId)
      found.source = `${source.kind === "person" ? "Doctor" : "Facility"} Name is required.`;
    setErrors(found);
    if (Object.keys(found).length) return;
    setBusy(true);
    setFailure("");
    try {
      const added = await addWithDetails(tenant.id, source.accountId, value);
      await client.invalidateQueries({ queryKey: ["classic", "crm-reports"] });
      toast.success("Opportunity saved successfully.");
      void navigate(`${CRM}/opportunity/${added.id}`);
    } catch (error) {
      setFailure(messageOf(error));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form
      noValidate
      aria-label="Add Opportunity"
      onSubmit={(event) => {
        event.preventDefault();
        void save();
      }}
    >
      <Panel title="Opportunity">
        {failure ? (
          <div className="cc-alert" data-tone="error" role="alert">
            {failure}
          </div>
        ) : null}
        <CreateBy
          by={source.by}
          onChange={source.setBy}
          hidden={source.fixed}
        />
        <SourceFields source={source} error={errors.source} />
        <OpportunityFields
          value={value}
          onChange={setValue}
          disabled={!canChange}
          errors={errors}
        />
      </Panel>
      <div className="cr-footer-buttons">
        <button
          type="submit"
          className="cc-btn cr-btn-green"
          disabled={busy || !canChange}
        >
          Save
        </button>
      </div>
    </form>
  );
}

/** `opportunity/:opportunityId`: an existing opportunity, changed with its details. */
export function EditOpportunityPage() {
  const { tenant } = useWorkspace();
  const { opportunityId = "" } = useParams();
  const client = useQueryClient();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const accounts = useAllAccounts();
  const found = useQuery({
    queryKey: [
      "classic",
      "crm-reports",
      "opportunity",
      tenant.id,
      opportunityId,
    ],
    retry: false,
    queryFn: () => fetchOpportunity(tenant.id, opportunityId),
  });
  const details = useOpportunityDetails(opportunityId);
  const [value, setValue] = useLoadedForm(found.data, details.data);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [failure, setFailure] = useState("");
  const [busy, setBusy] = useState(false);
  const account = (accounts.data?.rows ?? []).find(
    (row) => row.id === found.data?.account_id,
  );
  const header = useMemo(
    () => (found.data ? { title: found.data.name } : {}),
    [found.data],
  );
  useClassicHeader(header);
  const closed = Boolean(found.data?.closed_at);
  const canChange = access.canWrite("crm.change");

  const save = async () => {
    if (!found.data) return;
    const problems = opportunityErrors(value);
    if (value.stage !== found.data.stage && closed && !value.reason.trim())
      problems.reason = "Reason is required.";
    setErrors(problems);
    if (Object.keys(problems).length) return;
    setBusy(true);
    setFailure("");
    try {
      await saveWithDetails(tenant.id, found.data, value);
      await client.invalidateQueries({ queryKey: ["classic", "crm-reports"] });
      toast.success("Opportunity updated successfully.");
    } catch (error) {
      setFailure(messageOf(error));
    } finally {
      setBusy(false);
    }
  };

  return (
    <LoadState
      loading={found.isPending || details.isPending}
      error={found.error ?? details.error}
      onRetry={() => void found.refetch()}
    >
      {found.data ? (
        <form
          noValidate
          aria-label="Edit Opportunity"
          onSubmit={(event) => {
            event.preventDefault();
            void save();
          }}
        >
          <Panel
            title="Opportunity"
            actions={
              <span className="cc-chip">{APPROVAL[found.data.approval]}</span>
            }
          >
            {failure ? (
              <div className="cc-alert" data-tone="error" role="alert">
                {failure}
              </div>
            ) : null}
            {found.data.decision_reason ? (
              <p>Decision: {found.data.decision_reason}</p>
            ) : null}
            <FormGrid>
              <TextField
                label={
                  account?.directory_kind === "place"
                    ? "Facility Name"
                    : "Doctor Name"
                }
                value={account?.name ?? ""}
                disabled
              />
            </FormGrid>
            <OpportunityFields
              value={value}
              onChange={setValue}
              existing={found.data}
              disabled={!canChange || closed}
              errors={errors}
            />
          </Panel>
          {canChange ? (
            <div className="cr-footer-buttons">
              <SubmitButton opportunity={found.data} />
              <button
                type="submit"
                className="cc-btn cr-btn-green"
                disabled={busy}
              >
                Update
              </button>
            </div>
          ) : null}
        </form>
      ) : null}
    </LoadState>
  );
}

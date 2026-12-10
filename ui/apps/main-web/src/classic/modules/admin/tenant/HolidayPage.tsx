import {
  addSchedulingHolidayRuleApiV1TenantsTenantIdSchedulingHolidayRulesPost,
  addSchedulingHourExceptionApiV1TenantsTenantIdSchedulingOwnerOwnerIdHourExceptionsPost,
  generateSchedulingHolidaysApiV1TenantsTenantIdSchedulingHolidayRulesGeneratePost,
  listSchedulingHolidayRulesApiV1TenantsTenantIdSchedulingHolidayRulesGet,
  listSchedulingHourExceptionsApiV1TenantsTenantIdSchedulingOwnerOwnerIdHourExceptionsGet,
  removeSchedulingHolidayRuleApiV1TenantsTenantIdSchedulingHolidayRulesRuleIdRemovePost,
  removeSchedulingHourExceptionApiV1TenantsTenantIdSchedulingHourExceptionsExceptionIdRemovePost,
  type SchedulingHolidayGenerateBody,
  type SchedulingHolidayRuleBody,
  type SchedulingHolidayRuleModel,
  type SchedulingHourExceptionModel,
} from "@connect/api-contracts";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { fetchBranches, fetchPeople, type Branch } from "../../../../features/workspace/api";
import { guarded } from "../../../../lib/access";
import {
  DataGrid,
  DateField,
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
} from "../../../components";
import "../admin.css";
import { GridButtons, activeLabel, formatDate, formatDateTime, useAdminAction, useTenantId } from "../shared";

/**
 * The old "Holiday" page: the holiday grid (Status, Holiday, Title, Type, Observed, Created
 * By, Created On), the Holiday Management dialog and "Generate Occurrence". A holiday is a
 * day a branch office is closed: the scheduling module's hour exception with no hours. A
 * fixed or floating holiday is a repeating rule; generating its occurrences closes the
 * branches on the day it is observed.
 */

export interface HolidayRow extends SchedulingHourExceptionModel {
  branch: string;
}

export const listHolidays = (tenantId: string, branches: Branch[], year: number) =>
  guarded("scheduling.see", "the holidays", async () => {
    const lists = await Promise.all(
      branches.map((branch) =>
        listSchedulingHourExceptionsApiV1TenantsTenantIdSchedulingOwnerOwnerIdHourExceptionsGet(tenantId, "branches", branch.id, {
          first_day: `${year}-01-01`,
          last_day: `${year}-12-31`,
        }).then((found) => found.exceptions.map((item) => ({ ...item, branch: branch.name }))),
      ),
    );
    return lists.flat().sort((a, b) => a.day.localeCompare(b.day));
  });

export const addHoliday = (tenantId: string, branchId: string, day: string, title: string) =>
  guarded("scheduling.settings.change", "adding holidays", () =>
    addSchedulingHourExceptionApiV1TenantsTenantIdSchedulingOwnerOwnerIdHourExceptionsPost(tenantId, "branches", branchId, {
      day,
      stretches: [],
      reason: title,
    }),
  );

export const removeHoliday = (tenantId: string, id: string) =>
  guarded("scheduling.settings.change", "removing holidays", () =>
    removeSchedulingHourExceptionApiV1TenantsTenantIdSchedulingHourExceptionsExceptionIdRemovePost(tenantId, id),
  );

export const listHolidayRules = (tenantId: string) =>
  guarded("scheduling.see", "the holiday rules", () => listSchedulingHolidayRulesApiV1TenantsTenantIdSchedulingHolidayRulesGet(tenantId));

export const addHolidayRule = (tenantId: string, body: SchedulingHolidayRuleBody) =>
  guarded("scheduling.settings.change", "adding holidays", () => addSchedulingHolidayRuleApiV1TenantsTenantIdSchedulingHolidayRulesPost(tenantId, body));

export const generateHolidays = (tenantId: string, body: SchedulingHolidayGenerateBody) =>
  guarded("scheduling.settings.change", "adding holidays", () => generateSchedulingHolidaysApiV1TenantsTenantIdSchedulingHolidayRulesGeneratePost(tenantId, body));

export const removeHolidayRule = (tenantId: string, ruleId: string) =>
  guarded("scheduling.settings.change", "removing holidays", () =>
    removeSchedulingHolidayRuleApiV1TenantsTenantIdSchedulingHolidayRulesRuleIdRemovePost(tenantId, ruleId),
  );

const THIS_YEAR = new Date().getFullYear();
const YEARS = [THIS_YEAR - 1, THIS_YEAR, THIS_YEAR + 1, THIS_YEAR + 2].map((year) => ({ value: String(year), label: String(year) }));
const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"].map(
  (label, at) => ({ value: String(at + 1), label }),
);
/** Monday is 0, as the API counts. */
const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"].map((label, at) => ({ value: String(at), label }));
const OCCURRENCES = ["First", "Second", "Third", "Fourth", "Last"].map((label, at) => ({ value: String(at + 1), label }));
const DAYS = Array.from({ length: 31 }, (_, at) => ({ value: String(at + 1), label: String(at + 1) }));
const KIND_LABEL: Record<string, string> = { fixed: "Fixed", floating: "Floating" };

const rulesKey = (tenantId: string) => ["classic", "admin", "holiday-rules", tenantId];

/** How a rule reads: "July 4" or "Fourth Thursday of November". */
export function ruleWhen(rule: Pick<SchedulingHolidayRuleModel, "kind" | "month" | "day" | "weekday" | "occurrence">): string {
  const month = MONTHS[rule.month - 1]?.label ?? "";
  if (rule.kind === "fixed") return `${month} ${rule.day ?? ""}`.trim();
  const nth = OCCURRENCES[(rule.occurrence ?? 1) - 1]?.label ?? "";
  const weekday = WEEKDAYS[rule.weekday ?? 0]?.label ?? "";
  return `${nth} ${weekday} of ${month}`;
}

export function HolidayPage() {
  const tenantId = useTenantId();
  const access = useClassicAccess();
  const confirm = useConfirm();
  const action = useAdminAction();
  const [year, setYear] = useState(THIS_YEAR);
  const [adding, setAdding] = useState(false);
  const [generating, setGenerating] = useState(false);
  const branches = useQuery({ queryKey: ["classic", "admin", "branches", tenantId], queryFn: () => fetchBranches(tenantId) });
  const people = useQuery({ queryKey: ["classic", "admin", "people", tenantId], queryFn: () => fetchPeople(tenantId), retry: false });
  const rules = useQuery({ queryKey: rulesKey(tenantId), queryFn: () => listHolidayRules(tenantId), retry: false });
  const key = ["classic", "admin", "holidays", tenantId, year];
  const holidays = useQuery({
    queryKey: key,
    enabled: branches.isSuccess,
    queryFn: () => listHolidays(tenantId, (branches.data ?? []).filter((branch) => branch.active), year),
  });
  const canChange = access.canWrite("scheduling.settings.change");
  const names = new Map((people.data?.members ?? []).map((member) => [member.user_id, member.full_name || member.email]));
  const activeBranches = (branches.data ?? []).filter((branch) => branch.active);
  const ruleOf = (row: HolidayRow) => (rules.data?.rules ?? []).find((rule) => rule.active && rule.title === row.reason);
  const observedLabels = rules.data?.observed_rules ?? {};

  const columns: GridColumn<HolidayRow>[] = [
    { id: "status", header: "Status", value: (row) => activeLabel(row.active), cell: (row) => <StatusChip status={activeLabel(row.active)} />, width: 110 },
    { id: "day", header: "Holiday", value: (row) => row.day, cell: (row) => formatDate(row.day) },
    { id: "reason", header: "Title" },
    {
      id: "type",
      header: "Type",
      value: (row) => {
        const rule = ruleOf(row);
        return rule ? (KIND_LABEL[rule.kind] ?? rule.kind) : row.stretches.length ? "Short day" : "Closed";
      },
    },
    {
      id: "observed",
      header: "Observed",
      value: (row) => row.day,
      cell: (row) => {
        const rule = ruleOf(row);
        return rule && rule.observed !== "actual" ? `${formatDate(row.day)} (${observedLabels[rule.observed] ?? rule.observed})` : formatDate(row.day);
      },
    },
    { id: "branch", header: "Branch Office" },
    { id: "created_by", header: "Created By", value: (row) => (row.created_by ? (names.get(row.created_by) ?? "") : "") },
    { id: "created_at", header: "Created On", value: (row) => row.created_at, cell: (row) => formatDateTime(row.created_at) },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) =>
        canChange && row.active ? (
          <button
            type="button"
            className="ca-admin-link"
            onClick={async () => {
              if (await confirm({ message: `Delete the holiday ${row.reason || formatDate(row.day)}?`, danger: true }))
                await action.run(() => removeHoliday(tenantId, row.id), "Holiday deleted successfully.", { refresh: [key] });
            }}
          >
            Delete
          </button>
        ) : null,
    },
  ];

  return (
    <div className="ca-admin-page">
      <LoadState loading={branches.isPending || holidays.isPending} error={branches.error ?? holidays.error} onRetry={() => void holidays.refetch()}>
        <DataGrid
          label="Holiday"
          columns={columns}
          rows={holidays.data ?? []}
          rowKey={(row) => row.id}
          storageKey="admin-holidays"
          exportName="holidays"
          toolbar={
            <GridButtons>
              {canChange ? (
                <button type="button" className="cc-btn" onClick={() => setAdding(true)}>
                  Add Holiday
                </button>
              ) : null}
              {canChange ? (
                <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setGenerating(true)}>
                  Generate Occurrence
                </button>
              ) : null}
              <SelectField label="Year" options={YEARS} value={String(year)} onChange={(event) => setYear(Number(event.target.value))} />
            </GridButtons>
          }
        />
      </LoadState>
      {adding ? (
        <HolidayDialog
          branches={activeBranches}
          year={year}
          rules={rules.data?.rules ?? []}
          observedLabels={observedLabels}
          refreshKey={key}
          canChange={canChange}
          onClose={() => setAdding(false)}
        />
      ) : null}
      {generating ? <GenerateOccurrence branches={activeBranches} year={year} onClose={() => setGenerating(false)} /> : null}
    </div>
  );
}

type Kind = "date" | "fixed" | "floating";

function HolidayDialog({
  branches,
  year,
  rules,
  observedLabels,
  refreshKey,
  canChange,
  onClose,
}: {
  branches: Branch[];
  year: number;
  rules: SchedulingHolidayRuleModel[];
  observedLabels: Record<string, string>;
  refreshKey: unknown[];
  canChange: boolean;
  onClose: () => void;
}) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const confirm = useConfirm();
  const [title, setTitle] = useState("");
  const [kind, setKind] = useState<Kind>("date");
  const [day, setDay] = useState("");
  const [month, setMonth] = useState("");
  const [fixedDay, setFixedDay] = useState("");
  const [weekday, setWeekday] = useState("");
  const [occurrence, setOccurrence] = useState("");
  const [observed, setObserved] = useState("actual");
  const [description, setDescription] = useState("");
  const [branch, setBranch] = useState("all");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const observedOptions = Object.entries(observedLabels).map(([value, label]) => ({ value, label }));

  const save = async () => {
    const found: Record<string, string> = {};
    if (!title.trim()) found.title = "Title is Required";
    if (kind === "date" && !day) found.day = "Holiday is Required";
    if (kind !== "date" && !month) found.month = "Month is Required";
    if (kind === "fixed" && !fixedDay) found.fixedDay = "Day is Required";
    if (kind === "floating" && !weekday) found.weekday = "Weekday is Required";
    if (kind === "floating" && !occurrence) found.occurrence = "Occurrence is Required";
    setErrors(found);
    if (Object.keys(found).length) return;
    const targets = branch === "all" ? branches.map((item) => item.id) : [branch];
    if (kind === "date") {
      await action.run(
        async () => {
          for (const id of targets) await addHoliday(tenantId, id, day, title.trim());
        },
        "Holiday added successfully.",
        { refresh: [refreshKey], after: onClose },
      );
      return;
    }
    await action.run(
      async () => {
        const rule = await addHolidayRule(tenantId, {
          title: title.trim(),
          kind,
          month: Number(month),
          day: kind === "fixed" ? Number(fixedDay) : null,
          weekday: kind === "floating" ? Number(weekday) : null,
          occurrence: kind === "floating" ? Number(occurrence) : null,
          observed: observed as SchedulingHolidayRuleBody["observed"],
          description,
          branch_id: branch === "all" ? null : branch,
        });
        await generateHolidays(tenantId, { first_year: year, last_year: year, branch_ids: targets, rule_id: rule.id });
      },
      "Holiday added successfully.",
      { refresh: [refreshKey, rulesKey(tenantId)], after: onClose },
    );
  };

  const ruleColumns: GridColumn<SchedulingHolidayRuleModel>[] = [
    { id: "title", header: "Title" },
    { id: "kind", header: "Type", value: (row) => KIND_LABEL[row.kind] ?? row.kind },
    { id: "when", header: "When", value: (row) => ruleWhen(row) },
    { id: "observed", header: "Observed Rule", value: (row) => observedLabels[row.observed] ?? row.observed },
    { id: "branch", header: "Branch Office", value: (row) => (row.branch_id ? (branches.find((item) => item.id === row.branch_id)?.name ?? "") : "All Branch Offices") },
    { id: "next", header: "Next Dates", value: (row) => row.next_dates.map((item) => formatDate(item)).join(", ") },
    ...(canChange
      ? [
          {
            id: "action",
            header: "",
            sortable: false,
            filter: false as const,
            value: () => "",
            cell: (row: SchedulingHolidayRuleModel) => (
              <button
                type="button"
                className="ca-admin-link"
                onClick={async () => {
                  if (await confirm({ message: `Stop repeating the holiday ${row.title}? Days already added stay.`, danger: true }))
                    await action.run(() => removeHolidayRule(tenantId, row.id), "Holiday rule removed.", { refresh: [rulesKey(tenantId)] });
                }}
              >
                Remove
              </button>
            ),
          },
        ]
      : []),
  ];

  return (
    <Dialog
      title="Holiday Management"
      onClose={onClose}
      width={880}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={action.busy} onClick={() => void save()}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <FormGrid>
        <TextField label="Title" required value={title} error={errors.title} onChange={(event) => setTitle(event.target.value)} />
        <SelectField
          label="Type"
          options={[
            { value: "date", label: "One day" },
            { value: "fixed", label: "Fixed" },
            { value: "floating", label: "Floating" },
          ]}
          value={kind}
          onChange={(event) => setKind(event.target.value as Kind)}
        />
        {kind === "floating" ? (
          <>
            <SelectField label="Float Month" placeholder="Select" options={MONTHS} value={month} error={errors.month} onChange={(event) => setMonth(event.target.value)} />
            <SelectField label="Float Weekday" placeholder="Select" options={WEEKDAYS} value={weekday} error={errors.weekday} onChange={(event) => setWeekday(event.target.value)} />
            <SelectField
              label="Float Occurrence"
              placeholder="Select"
              options={OCCURRENCES}
              value={occurrence}
              error={errors.occurrence}
              onChange={(event) => setOccurrence(event.target.value)}
            />
          </>
        ) : null}
        {kind === "fixed" ? (
          <>
            <SelectField label="Fixed Month" placeholder="Select" options={MONTHS} value={month} error={errors.month} onChange={(event) => setMonth(event.target.value)} />
            <SelectField label="Fixed Day" placeholder="Select" options={DAYS} value={fixedDay} error={errors.fixedDay} onChange={(event) => setFixedDay(event.target.value)} />
          </>
        ) : null}
        {kind !== "date" ? (
          <SelectField
            label="Observed Rule"
            options={observedOptions.length ? observedOptions : [{ value: "actual", label: "On the day" }]}
            value={observed}
            hint={`Days for ${year} are added on Save; use Generate Occurrence for other years.`}
            onChange={(event) => setObserved(event.target.value)}
          />
        ) : (
          <DateField label="Holiday" required value={day} error={errors.day} onChange={(event) => setDay(event.target.value)} />
        )}
        <SelectField
          label="Branch Office"
          options={[{ value: "all", label: "All Branch Offices" }, ...branches.map((item) => ({ value: item.id, label: item.name }))]}
          value={branch}
          onChange={(event) => setBranch(event.target.value)}
        />
      </FormGrid>
      {kind !== "date" ? (
        <TextArea label="Description" placeholder="Description" value={description} onChange={(event) => setDescription(event.target.value)} />
      ) : null}
      <h3 className="ca-admin-section-title">Occurrence</h3>
      <DataGrid label="Repeating holidays" columns={ruleColumns} rows={rules.filter((rule) => rule.active)} rowKey={(row) => row.id} defaultPageSize={10} />
    </Dialog>
  );
}

function GenerateOccurrence({ branches, year, onClose }: { branches: Branch[]; year: number; onClose: () => void }) {
  const tenantId = useTenantId();
  const action = useAdminAction();
  const [first, setFirst] = useState(String(year));
  const [last, setLast] = useState(String(year + 1));
  const [error, setError] = useState<string>();

  const save = async () => {
    const start = Number(first);
    const end = Number(last);
    if (!Number.isInteger(start) || !Number.isInteger(end) || start < 2000 || end > 2100) {
      setError("Enter years between 2000 and 2100");
      return;
    }
    if (end < start) {
      setError("End Year must not be before Start Year");
      return;
    }
    if (end - start > 9) {
      setError("At most 10 years at a time");
      return;
    }
    setError(undefined);
    await action.run(
      () => generateHolidays(tenantId, { first_year: start, last_year: end, branch_ids: branches.map((item) => item.id) }),
      "Holiday occurrences generated.",
      { refresh: [["classic", "admin", "holidays", tenantId]], after: onClose },
    );
  };

  return (
    <Dialog
      title="Generate Occurrence"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn" disabled={action.busy} onClick={() => void save()}>
            Save
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Close
          </button>
        </>
      }
    >
      <p className="cc-field-hint">Closes the branch offices on each repeating holiday in these years. A day already changed is kept.</p>
      <FormGrid>
        <TextField label="Start Year" inputMode="numeric" value={first} error={error} onChange={(event) => setFirst(event.target.value)} />
        <TextField label="End Year" inputMode="numeric" value={last} onChange={(event) => setLast(event.target.value)} />
      </FormGrid>
    </Dialog>
  );
}

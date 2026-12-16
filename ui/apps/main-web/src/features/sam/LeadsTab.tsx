import { useCallback, useEffect, useState, type FormEvent } from "react";

import { messageOf } from "../../lib/api";
import { Field, useToast } from "@connect/ui-web";
import { useWorkspace } from "../../app/WorkspaceContext";
import {
  addGroup,
  addLead,
  changeMembers,
  deleteGroup,
  fetchEmails,
  fetchGroups,
  fetchLeads,
  setDoNotContact,
  updateGroup,
  updateLead,
  type FileImportResult,
  type Group,
  type Lead,
  type LeadEdit,
  type SavedEmail,
} from "./api";
import { UniversalImportWizard } from "../importing/UniversalImportWizard";
import { ImportsView } from "./ImportsView";
import { Problem } from "./parts";
import { markMeetingBooked } from "./scaleApi";

const PAGE = 50;

const statusLabel: Record<Lead["status"], string> = {
  active: "Sam can write",
  do_not_contact: "Do not contact",
  unsubscribed: "Unsubscribed",
  bounced: "Bad address",
  replied: "Talking with you",
};

const guessLabel: Record<string, string> = { first_name: "first name", company: "company" };

const emptyEdit: LeadEdit = {
  email: "",
  first_name: "",
  last_name: "",
  company: "",
  title: "",
  phone: "",
  website: "",
  city: "",
  industry: "",
  notes: "",
  template_id: null,
};

type View = { kind: "all" } | { kind: "needs" } | { kind: "group"; id: string };

function LeadForm({
  initial,
  emails,
  busy,
  title,
  submit,
  cancel,
  isNew,
}: {
  initial: LeadEdit;
  emails: SavedEmail[];
  busy: boolean;
  title: string;
  submit: (values: LeadEdit) => void;
  cancel: () => void;
  isNew: boolean;
}) {
  const [values, setValues] = useState<LeadEdit>(initial);
  const set = (name: keyof LeadEdit) => (event: { target: { value: string } }) =>
    setValues((existing) => ({ ...existing, [name]: event.target.value }));

  return (
    <form
      className="ad-card ad-card-pad sam-card"
      onSubmit={(event: FormEvent) => {
        event.preventDefault();
        submit(values);
      }}
      noValidate
    >
      <h2>{title}</h2>
      <Field
        id="lf-email"
        label="Email"
        type="email"
        value={values.email}
        onChange={set("email")}
        disabled={!isNew}
      />
      <div className="ws-row">
        <Field id="lf-first" label="First name" value={values.first_name} onChange={set("first_name")} />
        <Field id="lf-last" label="Last name" value={values.last_name} onChange={set("last_name")} />
      </div>
      <div className="ws-row">
        <Field id="lf-company" label="Company" value={values.company} onChange={set("company")} />
        <Field id="lf-title" label="Job title" value={values.title} onChange={set("title")} />
      </div>
      <div className="ws-row">
        <Field id="lf-phone" label="Phone" value={values.phone} onChange={set("phone")} />
        <Field id="lf-city" label="City" value={values.city} onChange={set("city")} />
        <Field id="lf-industry" label="Industry" value={values.industry} onChange={set("industry")} />
      </div>
      <Field id="lf-website" label="Website" value={values.website} onChange={set("website")} />
      <div className="ws-field">
        <label htmlFor="lf-notes">Notes</label>
        <textarea id="lf-notes" rows={2} value={values.notes} onChange={set("notes")} />
      </div>
      {!isNew ? (
        <div className="ws-field">
          <label htmlFor="lf-email-choice">Email this lead gets first</label>
          <select
            id="lf-email-choice"
            className="ws-select"
            value={values.template_id ?? ""}
            onChange={(event) =>
              setValues((existing) => ({ ...existing, template_id: event.target.value || null }))
            }
          >
            <option value="">Its group&apos;s email, or the default</option>
            {emails.map((email) => (
              <option key={email.id} value={email.id}>
                {email.name}
              </option>
            ))}
          </select>
        </div>
      ) : null}
      {!isNew && values.custom_fields && Object.keys(values.custom_fields).length > 0 ? (
        <div className="ws-row">
          {Object.entries(values.custom_fields).map(([key, val]) => (
            <Field
              key={key}
              id={`lf-custom-${key}`}
              label={key.replace(/_/g, " ")}
              value={val}
              onChange={(event) =>
                setValues((existing) => ({
                  ...existing,
                  custom_fields: { ...(existing.custom_fields ?? {}), [key]: event.target.value },
                }))
              }
            />
          ))}
        </div>
      ) : null}
      <div className="ws-actions">
        <button
          type="submit"
          className="button"
          disabled={
            busy || (isNew ? !values.email.trim() : !values.email.trim() && !values.phone.trim())
          }
        >
          {isNew ? "Add lead" : "Save"}
        </button>
        <button type="button" className="ws-link" onClick={cancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}

function ImportSummary({
  result,
  close,
  showNeeds,
}: {
  result: FileImportResult;
  close: () => void;
  showNeeds: () => void;
}) {
  const guessed = Object.entries(result.guessed);
  return (
    <section className="sam-result-box" role="status">
      <div className="sam-row-head">
        <strong>
          Added {result.added} {result.added === 1 ? "lead" : "leads"}
          {result.group_name ? ` to ${result.group_name}` : ""}.
        </strong>
        <button type="button" className="ws-link" onClick={close}>
          Close
        </button>
      </div>
      <ul>
        {result.duplicates > 0 ? <li>{result.duplicates} were already in your list.</li> : null}
        {result.suppressed > 0 ? (
          <li>{result.suppressed} were left out because they asked not to be contacted.</li>
        ) : null}
        {result.repeated > 0 ? <li>{result.repeated} appeared twice in the file.</li> : null}
        {guessed.map(([name, count]) => (
          <li key={name}>
            Filled in the {guessLabel[name] ?? name} of {count} from the address. They are marked
            &quot;Guessed&quot; so you can check them.
          </li>
        ))}
        {result.shared_inboxes > 0 ? (
          <li>
            {result.shared_inboxes} are team inboxes such as info@. Use a fallback like
            {" {{firstName|there}} "}so their emails still read well.
          </li>
        ) : null}
        {result.incomplete > 0 ? (
          <li>
            {result.incomplete} still have no first name or company.{" "}
            <button type="button" className="ws-link" onClick={showNeeds}>
              Show them
            </button>
          </li>
        ) : null}
        {result.invalid_total > 0 ? (
          <li>
            {result.invalid_total} rows could not be used:
            <ul>
              {result.invalid.map((row) => (
                <li key={row.line}>
                  Row {row.line}: {row.reason}
                </li>
              ))}
            </ul>
          </li>
        ) : null}
      </ul>
    </section>
  );
}

export function LeadsTab({ onChanged }: { onChanged: () => void }) {
  const { tenant } = useWorkspace();
  const [view, setView] = useState<View>({ kind: "all" });
  const [groups, setGroups] = useState<Group[]>([]);
  const [emails, setEmails] = useState<SavedEmail[]>([]);
  const [page, setPage] = useState<{ items: Lead[]; total: number } | null>(null);
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [limit, setLimit] = useState(PAGE);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [panel, setPanel] = useState<"" | "add" | "import" | "group">("");
  const [editing, setEditing] = useState<Lead | null>(null);
  const [imported, setImported] = useState<FileImportResult | null>(null);
  const [groupName, setGroupName] = useState("");
  const [groupEmail, setGroupEmail] = useState("");
  const [moveTo, setMoveTo] = useState("");
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [showImports, setShowImports] = useState(false);
  const toast = useToast();

  const current = view.kind === "group" ? groups.find((group) => group.id === view.id) : undefined;

  const loadSide = useCallback(async () => {
    const [found, saved] = await Promise.all([fetchGroups(tenant.id), fetchEmails(tenant.id)]);
    setGroups(found);
    setEmails(saved.items);
  }, [tenant.id]);

  const load = useCallback(async () => {
    setPage(
      await fetchLeads(tenant.id, search, limit, {
        groupId: view.kind === "group" ? view.id : undefined,
        needs: view.kind === "needs",
      }),
    );
  }, [tenant.id, search, limit, view]);

  const refresh = useCallback(() => {
    setLoadError("");
    Promise.all([load(), loadSide()]).catch((caught: unknown) => setLoadError(messageOf(caught)));
  }, [load, loadSide]);

  useEffect(() => {
    loadSide().catch((caught: unknown) => setLoadError(messageOf(caught)));
  }, [loadSide]);

  useEffect(() => {
    load().catch((caught: unknown) => setLoadError(messageOf(caught)));
  }, [load]);

  /** Runs one change. The outcome shows in a toast; a failure keeps the form open and can be retried. */
  const run = async (failed: string, work: () => Promise<string>) => {
    setBusy(true);
    try {
      toast.success(await work());
    } catch (caught) {
      toast.error(`${failed} ${messageOf(caught)}`, { label: "Try again", run: () => void run(failed, work) });
      return;
    } finally {
      setBusy(false);
    }
    onChanged();
    Promise.all([load(), loadSide()]).catch((caught: unknown) =>
      toast.error(`Your leads didn't refresh. ${messageOf(caught)}`, { label: "Try again", run: refresh }),
    );
  };

  const pick = (next: View) => {
    setView(next);
    setSelected(new Set());
    setLimit(PAGE);
    setPanel("");
    setEditing(null);
  };

  const toggle = (id: string) =>
    setSelected((existing) => {
      const next = new Set(existing);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const items = page?.items ?? [];
  const allChosen = items.length > 0 && items.every((lead) => selected.has(lead.id));
  const groupName_ = (id: string) => groups.find((group) => group.id === id)?.name ?? "";
  const emailName = (id: string | null) => emails.find((email) => email.id === id)?.name ?? "";

  if (showImports)
    return (
      <ImportsView
        onBack={() => setShowImports(false)}
        onChanged={() => {
          refresh();
          onChanged();
        }}
      />
    );

  return (
    <div className="sam-leads">
      <nav className="ad-card ad-card-pad sam-groups" aria-label="Lists">
        <h2>Lists</h2>
        <ul>
          <li>
            <button type="button" aria-pressed={view.kind === "all"} onClick={() => pick({ kind: "all" })}>
              All leads
            </button>
          </li>
          <li>
            <button
              type="button"
              aria-pressed={view.kind === "needs"}
              onClick={() => pick({ kind: "needs" })}
            >
              Need details
            </button>
          </li>
        </ul>
        <h3>Groups</h3>
        {groups.length === 0 ? <p className="ws-muted">No groups yet.</p> : null}
        <ul>
          {groups.map((group) => (
            <li key={group.id}>
              <button
                type="button"
                aria-pressed={view.kind === "group" && view.id === group.id}
                onClick={() => pick({ kind: "group", id: group.id })}
              >
                <span>{group.name}</span>
                <span className="ws-muted">{group.size}</span>
              </button>
            </li>
          ))}
        </ul>
        {panel === "group" ? (
          <form
            className="sam-teach"
            onSubmit={(event) => {
              event.preventDefault();
              void run(`The group ${groupName.trim()} was not made.`, async () => {
                const made = await addGroup(tenant.id, groupName, groupEmail || null);
                setGroupName("");
                setGroupEmail("");
                setPanel("");
                pick({ kind: "group", id: made.id });
                return `Group ${made.name} made. Select leads and add them to it.`;
              });
            }}
          >
            <Field id="new-group" label="Group name" value={groupName} onChange={(event) => setGroupName(event.target.value)} />
            <div className="ws-field">
              <label htmlFor="new-group-email">Email for this group</label>
              <select
                id="new-group-email"
                className="ws-select"
                value={groupEmail}
                onChange={(event) => setGroupEmail(event.target.value)}
              >
                <option value="">The default email</option>
                {emails.map((email) => (
                  <option key={email.id} value={email.id}>
                    {email.name}
                  </option>
                ))}
              </select>
            </div>
            <div className="ws-actions">
              <button type="submit" className="button" disabled={busy || !groupName.trim()}>
                Make group
              </button>
              <button type="button" className="ws-link" onClick={() => setPanel("")}>
                Cancel
              </button>
            </div>
          </form>
        ) : (
          <button type="button" className="button button-secondary" onClick={() => setPanel("group")}>
            New group
          </button>
        )}
      </nav>

      <div className="sam-leads-main">
        {loadError ? (
          <div className="ad-card ad-card-pad sam-card">
            <Problem text={`Your leads didn't load. ${loadError}`} />
            <button type="button" className="button button-secondary" onClick={refresh}>
              Try again
            </button>
          </div>
        ) : null}
        {imported ? (
          <ImportSummary
            result={imported}
            close={() => setImported(null)}
            showNeeds={() => {
              setImported(null);
              pick({ kind: "needs" });
            }}
          />
        ) : null}

        {panel === "add" ? (
          <LeadForm
            initial={emptyEdit}
            emails={emails}
            busy={busy}
            title="Add a lead"
            isNew
            cancel={() => setPanel("")}
            submit={(values) =>
              void run(`${values.email || "The lead"} was not added.`, async () => {
                const lead = await addLead(tenant.id, values);
                setPanel("");
                if (current) await changeMembers(tenant.id, current.id, [lead.id], true);
                return `Added ${lead.email}${current ? ` to ${current.name}` : ""}.`;
              })
            }
          />
        ) : null}
        {panel === "import" ? (
          <UniversalImportWizard
            entityType="outreach.lead"
            targetScopeId={current?.id ?? ""}
            groups={groups}
            onClose={() => setPanel("")}
            onCompleted={() => {
              refresh();
              onChanged();
            }}
          />
        ) : null}
        {editing ? (
          <LeadForm
            key={editing.id}
            initial={{
              email: editing.email,
              first_name: editing.first_name,
              last_name: editing.last_name,
              company: editing.company,
              title: editing.title,
              phone: editing.phone,
              website: editing.website,
              city: editing.city,
              industry: editing.industry,
              notes: editing.notes,
              custom_fields: editing.custom_fields ?? {},
              template_id: editing.template_id,
            }}
            emails={emails}
            busy={busy}
            title={`Edit ${editing.email || editing.phone || editing.first_name || "lead"}`}
            isNew={false}
            cancel={() => setEditing(null)}
            submit={(values) =>
              void run(`${editing.email || editing.phone || "Lead"} was not saved.`, async () => {
                await updateLead(tenant.id, editing.id, values);
                setEditing(null);
                return `${editing.email || editing.phone || "Lead"} saved.`;
              })
            }
          />
        ) : null}

        <section className="ad-card ad-card-pad sam-card" aria-labelledby="leads-title">
          <div className="sam-list-head">
            <h2 id="leads-title">
              {view.kind === "all" ? "All leads" : view.kind === "needs" ? "Leads that need details" : current?.name}
              {page ? ` (${page.total})` : ""}
            </h2>
            <div className="ws-actions">
              <button type="button" className="button" onClick={() => setPanel("import")}>
                Import a file
              </button>
              <button type="button" className="button button-secondary" onClick={() => setPanel("add")}>
                Add a lead
              </button>
              <button type="button" className="button button-secondary" onClick={() => setShowImports(true)}>
                Imports
              </button>
            </div>
          </div>

          {view.kind === "needs" ? (
            <p className="ws-muted">
              These leads have no first name or company, or have a detail Sam guessed. Fix them
              with Edit, or use a fallback in your email like {"{{firstName|there}}"} so Sam can
              still write to them.
            </p>
          ) : null}

          {current ? (
            <div className="sam-group-bar">
              <div className="ws-field">
                <label htmlFor="group-email">Email this group gets</label>
                <select
                  id="group-email"
                  className="ws-select"
                  value={current.template_id ?? ""}
                  disabled={busy}
                  onChange={(event) =>
                    void run(`The email for ${current.name} was not changed.`, async () => {
                      await updateGroup(tenant.id, current.id, current.name, event.target.value || null);
                      return `Saved. New first emails to ${current.name} use that email.`;
                    })
                  }
                >
                  <option value="">The default email</option>
                  {emails.map((email) => (
                    <option key={email.id} value={email.id}>
                      {email.name}
                    </option>
                  ))}
                </select>
              </div>
              <button
                type="button"
                className="ws-link"
                disabled={busy}
                onClick={() => {
                  const name = window.prompt("New name for this group", current.name);
                  if (!name) return;
                  void run(`${current.name} was not renamed.`, async () => {
                    await updateGroup(tenant.id, current.id, name, current.template_id);
                    return `Renamed to ${name}.`;
                  });
                }}
              >
                Rename
              </button>
              <button
                type="button"
                className="ws-link"
                disabled={busy}
                onClick={() => {
                  if (!window.confirm(`Remove the group ${current.name}? Its leads stay in your list.`)) return;
                  void run(`${current.name} was not removed.`, async () => {
                    await deleteGroup(tenant.id, current.id);
                    pick({ kind: "all" });
                    return `${current.name} removed. Its leads are still in your list.`;
                  });
                }}
              >
                Remove group
              </button>
            </div>
          ) : null}

          <form
            className="ws-search"
            role="search"
            onSubmit={(event) => {
              event.preventDefault();
              setSearch(query.trim());
            }}
          >
            <input
              type="search"
              aria-label="Search leads"
              placeholder="Search by name, email or company"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
            <button type="submit" className="button button-secondary">
              Search
            </button>
          </form>

          {selected.size > 0 ? (
            <div className="sam-bulk" role="toolbar" aria-label="Selected leads">
              <strong>{selected.size} selected</strong>
              <select
                aria-label="Group to add them to"
                className="ws-select"
                value={moveTo}
                onChange={(event) => setMoveTo(event.target.value)}
              >
                <option value="">Add to a group...</option>
                {groups.map((group) => (
                  <option key={group.id} value={group.id}>
                    {group.name}
                  </option>
                ))}
              </select>
              <button
                type="button"
                className="button button-secondary"
                disabled={busy || !moveTo}
                onClick={() =>
                  void run(`The selected leads were not added to ${groupName_(moveTo)}.`, async () => {
                    const done = await changeMembers(tenant.id, moveTo, [...selected], true);
                    setSelected(new Set());
                    return `Added ${done.changed} to ${done.group.name}.`;
                  })
                }
              >
                Add
              </button>
              {current ? (
                <button
                  type="button"
                  className="button button-secondary"
                  disabled={busy}
                  onClick={() =>
                    void run(`The selected leads were not taken out of ${current.name}.`, async () => {
                      const done = await changeMembers(tenant.id, current.id, [...selected], false);
                      setSelected(new Set());
                      return `Took ${done.changed} out of ${current.name}.`;
                    })
                  }
                >
                  Take out of this group
                </button>
              ) : null}
              <button
                type="button"
                className="ws-link"
                disabled={busy}
                onClick={() =>
                  void run("Some selected leads were not marked do not contact.", async () => {
                    const chosen = items.filter((lead) => selected.has(lead.id) && lead.status === "active");
                    for (const lead of chosen) await setDoNotContact(tenant.id, lead.id, true);
                    setSelected(new Set());
                    return `Sam will not write to ${chosen.length} ${chosen.length === 1 ? "lead" : "leads"}.`;
                  })
                }
              >
                Mark do not contact
              </button>
              <button type="button" className="ws-link" onClick={() => setSelected(new Set())}>
                Clear
              </button>
            </div>
          ) : null}

          {page && items.length === 0 ? (
            <p className="ws-muted">
              {view.kind === "all"
                ? "No leads yet. Import a file or add one."
                : view.kind === "needs"
                  ? "Every lead has the details Sam needs."
                  : "No leads in this group yet. Select leads under All leads and add them here."}
            </p>
          ) : null}
          {items.length > 0 ? (
            <div className="ws-table-wrap">
              <table className="ws-table">
                <thead>
                  <tr>
                    <th scope="col" className="sam-check">
                      <input
                        type="checkbox"
                        aria-label="Select all shown"
                        checked={allChosen}
                        onChange={() =>
                          setSelected(allChosen ? new Set() : new Set(items.map((lead) => lead.id)))
                        }
                      />
                    </th>
                    <th scope="col">Lead</th>
                    <th scope="col">Company</th>
                    <th scope="col">Status</th>
                    <th scope="col">Groups and email</th>
                    <th scope="col">
                      <span className="visually-hidden">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((lead) => {
                    const name = [lead.first_name, lead.last_name].filter(Boolean).join(" ");
                    const locked = lead.status === "unsubscribed" || lead.status === "bounced";
                    return (
                      <tr key={lead.id} data-selected={selected.has(lead.id) ? "true" : undefined}>
                        <td className="sam-check">
                          <input
                            type="checkbox"
                            aria-label={`Select ${lead.email}`}
                            checked={selected.has(lead.id)}
                            onChange={() => toggle(lead.id)}
                          />
                        </td>
                        <td>
                          <strong>{name || "No name"}</strong>
                          {lead.guessed.includes("first_name") ? (
                            <span className="ws-chip" data-tone="accent" title="Taken from the address">
                              Guessed
                            </span>
                          ) : null}
                          {lead.shared_inbox ? (
                            <span className="ws-chip" data-tone="quiet" title="A team inbox, not a person">
                              Team inbox
                            </span>
                          ) : null}
                          {lead.moved ? (
                            <span className="ws-chip" data-tone="accent" title={lead.moved}>
                              May have moved
                            </span>
                          ) : null}
                          <p className="ws-muted">
                            {lead.email || lead.phone || "No email"}
                            {lead.email && lead.phone ? ` · ${lead.phone}` : ""}
                            {lead.title ? ` · ${lead.title}` : ""}
                          </p>
                          {lead.custom_fields && Object.keys(lead.custom_fields).length > 0 ? (
                            <p className="ws-muted">
                              {Object.entries(lead.custom_fields)
                                .slice(0, 4)
                                .map(([k, v]) => `${k.replace(/_/g, " ")}: ${v}`)
                                .join(" · ")}
                            </p>
                          ) : null}
                        </td>
                        <td>
                          {lead.company || <span className="ws-muted">Missing</span>}
                          {lead.guessed.includes("company") ? (
                            <span className="ws-chip" data-tone="accent" title="Taken from the address">
                              Guessed
                            </span>
                          ) : null}
                          {lead.org_name && lead.org_name !== lead.company ? (
                            <p className="ws-muted">Organization: {lead.org_name}</p>
                          ) : null}
                          {lead.moved ? <p className="ws-muted">{lead.moved}</p> : null}
                        </td>
                        <td>
                          <span className="ws-chip" data-tone={lead.status === "active" ? "good" : "quiet"}>
                            {statusLabel[lead.status]}
                          </span>
                          {lead.send_problem ? <p className="ws-muted">{lead.send_problem}</p> : null}
                        </td>
                        <td>
                          {lead.group_ids.map((id) => (
                            <span key={id} className="ws-chip" data-tone="quiet">
                              {groupName_(id)}
                            </span>
                          ))}
                          {lead.template_id ? (
                            <p className="ws-muted">Email: {emailName(lead.template_id)}</p>
                          ) : null}
                        </td>
                        <td>
                          <div className="ws-actions">
                            <button
                              type="button"
                              className="ws-link"
                              onClick={() => {
                                setPanel("");
                                setEditing(lead);
                              }}
                            >
                              Edit<span className="visually-hidden"> {lead.email}</span>
                            </button>
                            {locked ? null : (
                              <button
                                type="button"
                                className="ws-link"
                                disabled={busy}
                                onClick={() =>
                                  void run(`${lead.email} was not changed.`, async () => {
                                    const stop = lead.status !== "do_not_contact";
                                    await setDoNotContact(tenant.id, lead.id, stop);
                                    return stop
                                      ? `Sam will not write to ${lead.email}.`
                                      : `Sam can write to ${lead.email} again.`;
                                  })
                                }
                              >
                                {lead.status === "do_not_contact" ? "Allow" : "Stop"}
                                <span className="visually-hidden"> {lead.email}</span>
                              </button>
                            )}
                            {locked ? null : (
                              <button
                                type="button"
                                className="ws-link"
                                disabled={busy}
                                onClick={() =>
                                  void run(`The meeting was not marked for ${lead.email}.`, async () => {
                                    await markMeetingBooked(tenant.id, lead.id);
                                    return `Meeting booked with ${lead.email}. Sam stops emailing them, and it counts as a meeting.`;
                                  })
                                }
                              >
                                Mark meeting booked
                                <span className="visually-hidden"> {lead.email}</span>
                              </button>
                            )}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : null}
          {page && items.length < page.total ? (
            <button
              type="button"
              className="button button-secondary"
              onClick={() => setLimit((size) => Math.min(size + PAGE, 100))}
              disabled={limit >= 100}
            >
              {limit >= 100 ? "Search to find more" : "Show more"}
            </button>
          ) : null}
        </section>
      </div>
    </div>
  );
}
